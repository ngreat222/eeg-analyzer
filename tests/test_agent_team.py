import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from eegapp import APP_NAME
from eegapp.core import agent_team, workbench


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "project": "example", "flow": [], "tables": {}, "attachments": {},
            "window_context": {"当前记录": "record-1"},
            "team_context": {"review_ica": True, "事件条件": {"square": 72, "rt": 71}},
        }
        self.refs = []
        for index, excluded in enumerate([False, False, True]):
            name = f"IC-{index:03d}.png"
            self.refs.append(("attachment", name))
            self.state["attachments"][name] = {
                "ica": {"record": "record-1", "fit": "fit-a", "component": index, "excluded": excluded},
                "picture": name,
            }
        mock = patch.object(agent_team.attachments, "prepare", side_effect=lambda f: (
            {"文件名": f["picture"]}, "", "data:image/png;base64,dGVzdA=="))
        mock.start()
        self.addCleanup(mock.stop)

    @staticmethod
    def request_data(req):
        system, user = json.loads(req.data)["messages"]
        role = next(role for role, label in agent_team.ROLES.items() if system["content"].startswith(f"你是 {APP_NAME} 的{label}。"))
        content = user["content"]
        evidence = json.loads(content[0]["text"] if isinstance(content, list) else content)
        return role, evidence

    @staticmethod
    def reply(summary="观察完成", ready=True, items=()):
        return {"content": json.dumps({"summary": summary, "ready": ready, "components": [
            {"target": name, "decision": decision, "reason": reason} for name, decision, reason in items]})}

    def run_review(self, transport, **kwargs):
        return agent_team.review(self.state, self.refs, "检查当前记录", "test-key",
                                 provider="自定义兼容服务", model="test", endpoint="http://localhost/v1",
                                 transport=transport, **kwargs)

    def test_independent_parallel_reviews_then_grounded_consensus(self):
        barrier = threading.Barrier(2, timeout=3)
        visited, progress = {}, []
        def transport(req, provider, _, stopped):
            role, evidence = self.request_data(req)
            visited[role] = evidence
            self.assertFalse(stopped())
            self.assertNotIn("tools", json.loads(req.data))
            if role == "team_coordinator":
                self.assertEqual(set(evidence["独立意见"]), {"质控智能体", "复核智能体"})
                return self.reply("同意第一项，第二项需人工复核")
            self.assertNotIn("独立意见", evidence)
            self.assertEqual(req.get_header("Authorization"), "Bearer test-key")
            barrier.wait()
            return self.reply(role, items=[("IC-000.png", "exclude", role + " 额部慢波"),
                                           ("IC-001.png", "exclude" if role == "team_quality" else "keep", "背景活动"),
                                           ("IC-002.png", "exclude", "继续保留既有排除标记")])
        result = self.run_review(transport, progress=progress.append)
        self.assertEqual(len(visited), 3)
        self.assertEqual(visited["team_quality"]["证据"], visited["team_reviewer"]["证据"])
        self.assertEqual(result.disagreements, ["IC-001.png"])
        self.assertFalse(result.can_continue)
        self.assertFalse(result.needs_input)
        self.assertEqual(len(result.trace), 3)
        self.assertEqual(len(result.proposals), 1)
        proposal = result.proposals[0]
        self.assertEqual((proposal["component"], proposal["fit"], proposal["record"], proposal["image_ref"]),
                         (0, "fit-a", "record-1", "IC-000.png"))
        self.assertIn("质控智能体", proposal["reason"])
        self.assertIn("复核智能体", proposal["reason"])
        self.assertFalse(proposal["before"])
        self.assertTrue(proposal["after"])
        self.assertFalse(self.state["attachments"]["IC-000.png"]["ica"]["excluded"])
        self.assertEqual(progress[-1]["tool"], "team_coordinator")
        self.assertEqual(progress[-1]["phase"], "done")

    def test_unseen_missing_and_unbound_inputs_fail_closed(self):
        def invalid(req, *args):
            return self.reply(items=[("other-record.png", "exclude", "不在当前图集中")])
        with self.assertRaisesRegex(workbench.ModelRequestError, "未展示") as error:
            self.run_review(invalid)
        self.assertFalse(error.exception.proposals)
        missing = self.run_review(lambda *args: self.reply())
        self.assertFalse(missing.can_continue)
        self.assertFalse(missing.proposals)
        self.assertEqual(len(missing.disagreements), 3)
        self.state["attachments"]["IC-001.png"]["ica"]["fit"] = "previous-fit"
        with self.assertRaisesRegex(ValueError, "同一次"):
            self.run_review(invalid)
        self.refs = []
        with self.assertRaisesRegex(ValueError, "成分图"):
            self.run_review(invalid)

    def test_generic_readiness_requires_every_role(self):
        self.refs = []
        self.state["team_context"].update(review_ica=False, 原始事件计数={"square": 80, "rt": 74},
                                          分段保留数={"square": 72, "rt": 71})
        for blocked in (None, *agent_team.ROLES):
            with self.subTest(role=blocked):
                def transport(req, *_):
                    role, _evidence = self.request_data(req)
                    return self.reply(ready=role != blocked)
                result = self.run_review(transport)
                self.assertEqual(result.can_continue, blocked is None)
                self.assertEqual(result.needs_input, blocked is not None)
                self.assertEqual(result.proposals, [])
                self.assertIn("square 80、rt 74", result.answer)
                self.assertIn("square 72、rt 71", result.answer)

    def test_role_connections_are_private_and_coordinator_receives_text_only(self):
        self.state["previous_review"] = "上一轮的候选意见"
        overrides = {
            "team_reviewer": ("review-secret", "OpenAI", "review-vision", "https://review.test/v1"),
            "team_coordinator": ("coord-secret", "DeepSeek", "deepseek-v4-pro", "https://coord.test/v1"),
        }
        selected = {**overrides, "team_quality": ("test-key", "自定义兼容服务", "test", "http://localhost/v1")}
        def transport(req, provider, _, stopped):
            role, _evidence = self.request_data(req)
            self.assertEqual("上一轮的候选意见" in json.dumps(_evidence, ensure_ascii=False), role == "team_coordinator")
            token, expected_provider, model, url = selected[role]
            self.assertEqual(provider, expected_provider)
            self.assertEqual(req.full_url, url + "/chat/completions")
            self.assertEqual(req.get_header("Authorization"), "Bearer " + token)
            body = json.loads(req.data)
            self.assertEqual(body["model"], model)
            self.assertEqual(isinstance(body["messages"][1]["content"], list), role != "team_coordinator")
            for secret, *_ in selected.values():
                self.assertNotIn(secret.encode(), req.data)
            return self.reply()
        result = self.run_review(transport, role_connections=overrides)
        self.assertEqual(len(result.trace), 3)
        self.assertNotIn("secret", repr(result))
        with self.assertRaisesRegex(ValueError, "质控智能体.*只接收文字"):
            self.run_review(lambda *_: self.fail("不应发送任何图片"),
                            role_connections={"team_quality": overrides["team_coordinator"]})

    def test_filename_is_not_visual_evidence_and_models_do_not_set_write_status(self):
        self.refs = self.refs[:1]
        def transport(req, *_):
            role, _ = self.request_data(req)
            if role == "team_coordinator":
                return self.reply("状态已更新。")
            reason = "image/png" if role == "team_reviewer" else "额部慢波"
            return self.reply(items=[("IC-000.png", "exclude", reason)])
        result = self.run_review(transport)
        self.assertEqual(result.proposals, [])
        self.assertEqual(result.disagreements, ["IC-000.png"])
        self.assertFalse(result.can_continue)
        self.assertIn("项目写入 0 项", result.answer.splitlines()[0])

    def test_cancelled_request_never_dispatches_coordinator(self):
        started = threading.Barrier(3, timeout=3)
        stop = threading.Event()
        called = []
        def transport(req, provider, _, cancelled):
            role, _evidence = self.request_data(req)
            called.append(role)
            started.wait()
            stop.wait(3)
            return self.reply()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.run_review, transport, cancelled=stop.is_set)
            started.wait()
            stop.set()
            with self.assertRaisesRegex(workbench.ModelRequestError, "已停止"):
                future.result(timeout=3)
        self.assertCountEqual(called, ["team_quality", "team_reviewer"])


if __name__ == "__main__":
    unittest.main()
