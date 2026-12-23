from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    title: str | None = Field(default=None, description="Question text")
    question: str | None = Field(default=None, description="Alias for title")
    options: str | list[str] | None = Field(
        default=None,
        description="Options separated by \\n or as a list of strings",
    )
    type: str | int | None = Field(
        default=None,
        description="Question type: single/multiple/judgement/completion or 1/2/3/4",
    )
    # OCS 5.x (v2) image/formula optimization fields
    images: list[str] | str | None = Field(
        default=None,
        description="Base64 data URLs ordered for [图片1], [图片2], ...",
    )
    suggestion_title: str | None = Field(
        default=None,
        description="Title with image URLs replaced by [图片N] placeholders",
    )
    suggestion_options: str | list[str] | None = Field(
        default=None,
        description="Options with image URLs replaced by [图片N] placeholders",
    )
    token: str | None = Field(default=None, description="Optional auth token")

    def resolved_title(self) -> str:
        return self.title or self.question or ""


class QueryData(BaseModel):
    question: str
    answer: str
    type: str = ""


class QueryResponse(BaseModel):
    code: int
    data: QueryData | None = None
    msg: str = "success"


class StatsData(BaseModel):
    total: int
    hit_count: int
    miss_count: int


class StatsResponse(BaseModel):
    code: int = 0
    data: StatsData
    msg: str = "success"
