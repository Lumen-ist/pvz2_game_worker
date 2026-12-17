"""统一异常类型。"""


class StepError(RuntimeError):
    """流程层面的失败，带可读原因。"""
