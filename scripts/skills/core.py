"""只处理单次授权导出的数据。报告按输入序号定位，不回显标识及正文。"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Key = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9一-鿿_.:/-]{1,96}$")]
Text = Annotated[str, StringConstraints(min_length=1, max_length=65536, pattern=r"\S")]
Positive = Annotated[int, Field(gt=0, le=10**15)]
Count = Annotated[int, Field(ge=0, le=10**15)]
Rows = Field(min_length=1, max_length=2000)
Money = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,9})?$")]
Currency = Annotated[str, StringConstraints(pattern="^[A-Z]{3}$")]


class Input(BaseModel):
    """所有层拒绝隐式转换与未知字段，防止拼错字段后静默放行。"""

    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)


class Audit:
    def __init__(self):
        self.findings = []
        self.total = 0

    def flag(self, code, **positions):
        self.total += 1
        if len(self.findings) < 100:
            self.findings.append(dict(code=code, **positions))

    def report(self, **metrics):
        return dict(
            status="review" if self.total else "pass",
            metrics=metrics,
            findingCount=self.total,
            findings=self.findings,
            truncated=self.total > len(self.findings),
        )


def index(rows):
    """业务键不能覆盖已有证据。"""
    result = {row.id: i for i, row in enumerate(rows, 1)}
    if len(result) != len(rows):
        raise ValueError("duplicate_id")
    return result
