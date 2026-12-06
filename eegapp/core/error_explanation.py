"""Turn a workflow failure into an explanation without sending project data or logs."""
import json
import re
from dataclasses import dataclass
from urllib.request import Request

from .. import APP_NAME


@dataclass(frozen=True)
class Issue:
    stage: str
    symptom: str
    next_step: str

    def summary(self):
        return f"{self.stage}遇到问题。{self.symptom}\n{self.next_step}"


# Every string crossing the model boundary comes from these local descriptions.
# Exceptions may include an entire CSV row, an API credential, or an absolute path.
_RULES = (
    (r"没有.*(?:ica 图|可复核的.*成分图)|请先.*拟合 ica|请重新生成成分图",
     "还没有这条记录的 ICA 成分图。", "打开「预处理」，选中当前记录并拟合 ICA，然后再让助手看图。"),
    (r"只接收文字|不支持.*(?:图像|图片)|does not support image",
     "当前模型只能读取文字。", "要查看脑电图像，请选择支持图片的模型。使用多智能体时，在「更多 → 协作模型」里更换负责看图的模型。"),
    (r"仅支持更新已有参数|参数预览仍未生成|当前步骤不支持的操作|不是可调整的字段",
     "助手没有找到这一步里要改的设置。", "在当前步骤打开「参数设置」，选择要改的项目，或把要调整的数值告诉助手。"),
    (r"结构化的复核意见|可核对的 json|模型意见缺少|独立复核缺少|成分意见格式",
     "模型没有给出可逐项核对的判断。", "可以重试本次复核，或在「更多 → 协作模型」里换一个审阅模型。"),
    (r"没有可用的事件|没有事件|没有.*事件标记|no matching events", "当前记录缺少可用于分段的事件。", "打开「事件与分段」核对当前记录的事件表。做事件相关分析时，先导入或标记这条记录的事件，再分段。"),
    (r"尚未勾选分段事件", "当前没有勾选要用于分段的事件。", "打开「事件与分段」里的分段设置，勾选这条记录要分析的事件种类后再运行。"),
    (r"没有分段|还没有分段|没有.*分段好|请先.*分段", "所选记录缺少已生成的分段。", "在「事件与分段」生成分段，或在项目中导入已有的分段文件，然后重新选择分析数据。"),
    (r"没有条件|缺少.*条件|没有.*试次|至少选择一个条件|没有标签|没有有效标签|有效类别|至少.*类别|缺少分段标签|没有保留试次|交叉验证折数", "当前条件、标签或保留的试次数无法支持这次分析。", "查看所选分段中各条件保留的试次数，再核对分析页面的条件和标签选择。"),
    (r"(?:时间窗|时间段|基线|时间范围|结束时间|截取时间段).*(?:超出|晚于|超限|不在)|out of bounds.*time", "时间设置超出分段范围，或起止顺序有误。", "查看分段的开始和结束时间，把指标窗和基线放在该范围内，确认结束晚于开始。"),
    (r"nyquist|采样率的一半|频率上限|频率范围须|指标频段须", "所选频段与采样率或分析频率范围不匹配。", "查看记录的采样率，将上限设在采样率的一半以下，并确认频段下限小于上限。"),
    (r"找不到通道|没有共同.*通道|通道序号|请填写.*通道|没有通道名", "所选通道与当前数据的通道列表不匹配。", "打开通道选择，按当前记录已有的电极名重新勾选；多条记录一起分析时，选择共有通道。"),
    (r"ica 分解已改变|去除清单含|ica.*(?:rank|component)", "当前 ICA 分解与成分选择不匹配。", "在该记录中重新打开 ICA 成分图，核对本次拟合的编号，再预览要排除的成分。"),
    (r"缺失值|无穷大|没有剩余可用样本|array must not contain infs or nans", "输入中含无效采样，或标记后已没有可分析的信号。", "检查波形及坏段范围，确认保留区间内还有有效信号。"),
    (r"形状不一致|数量要一致|数量不同|shape mismatch|incompatible dimensions", "输入数据的数量或维度不一致。", "核对每条记录的通道、试次和时间维度，并确认标签文件与同一条记录配对。"),
    (r"已在另|已移动|已变化|已修改|记录已切换|在另一处", "当前界面引用的项目内容或文件已发生变化。", "重新打开对应记录，检查最新值，然后重新预览并决定是否采用修改。"),
    (r"no such file|filenotfounderror|找不到.*文件|系统找不到指定的文件", "软件无法找到所需文件。", "在项目中核对文件位置。如果移动过数据，请重新选择现有文件后再运行。"),
    (r"permissionerror|permission denied|拒绝访问|无法写入|没有写入权限", "软件读取或保存文件时遇到权限限制。", "检查目标目录是否可写、文件是否被占用，或选择自己的项目目录重新导出。"),
    (r"memoryerror|out of memory|unable to allocate", "可用内存不足以完成本次计算。", "先选一条记录或较短的时间范围重新运行，再逐步扩大分析范围。"),
    (r"not json serializable|cannot serialize|无法序列化", "软件在转换数据格式时遇到不支持的值。", "打开日志核对出错的处理步骤。该问题可能需要修复软件的数据转换；保留原始记录和本次错误日志。"),
    (r"已在其他窗口|发生变化|已变化", "数据已在其他位置修改，当前界面的内容可能已过期。", "重新打开原记录或对话，核对最新内容后再修改。"),
    (r"找不到.*braindecode|缺少.*braindecode|未安装 braindecode|缺少本地 cnn", "CNN 训练环境缺少所需组件。", f"检查当前 {APP_NAME} 安装是否包含神经网络运行库；已有分段可以保留，修复环境后再训练。"),
    (r"401\b|403\b|认证失败|invalid api key|unauthorized", "模型服务拒绝了本次身份验证。", "打开助手的模型连接，核对当前服务地址、模型和密钥后重试。"),
    (r"429\b|rate limit|请求过于频繁|限流|额度", "模型服务的调用频率或额度受限。", "稍后重试；如果持续出现，请核对当前服务的可用额度。"),
    (r"ssl|tls|unexpected_eof|连接|timed? ?out|timeout|urlopen|connection|服务暂时不可用", "助手与模型服务之间的连接未能完成。", "核对模型服务地址和当前网络或代理，连接恢复后再发送一次。"),
)

_STAGES = ("批量预处理", "批量分析", "事件与分段", "事件", "分段", "预处理", "ICA", "ERP", "时频", "RSA", "打开页面",
           "高低通", "陷波", "重参考", "坏道插值", "通道", "报告导出",
           "CNN", "解码", "滤波", "重采样", "报告", "导出", "模型请求", "助手操作", "导入", "波形")


def classify(title, reason, details=""):
    stage = next((term for term in _STAGES if term.casefold() in str(title).casefold()), "工作窗口")
    # Tracebacks contain unrelated source lines. Use only the final exception line.
    tail = str(details).strip().splitlines()[-1:] if details else []
    text = " ".join([str(reason), *tail]).casefold()
    for pattern, symptom, action in _RULES:
        if re.search(pattern, text):
            return Issue(stage, symptom, action)
    return Issue(stage, "这一步没有顺利完成。",
                 "先核对当前记录和这一步的设置。打开详情或运行日志可以查看原始提示。")


def model_explanation(issue, connection):
    """One text-only request, no workbench tools, retries, attachments, or history."""
    from .workbench import _read_model_reply

    key, _, model, base = connection
    messages = [
        {"role": "system", "content": f"你是 {APP_NAME} 脑电分析软件的技术支持。根据提供的故障摘要，用简短中文说明用户现在能做的具体检查。"
         "只解释，不执行操作。不虚构检查结果，不重复报告项目已修改。不要求用户上传原始数据或密钥。用一到三句话。"},
        {"role": "user", "content": issue.summary()},
    ]
    payload = {"model": model, "messages": messages, "max_tokens": 700}
    request = Request(base.rstrip("/") + "/chat/completions", data=json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"}, method="POST")
    if key:
        request.add_unredirected_header("Authorization", "Bearer " + key)
    reply = _read_model_reply(request, 45, None)
    answer = reply.get("content")
    if not isinstance(answer, str) or reply.get("tool_calls"):
        raise ValueError("模型未返回文字说明")
    answer = re.sub(r"<think>[\s\S]*?(?:</think>|$)", "", answer, flags=re.I).strip()
    if not answer:
        raise ValueError("模型未返回文字说明")
    return answer[:1600]
