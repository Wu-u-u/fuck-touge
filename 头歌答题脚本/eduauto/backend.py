"""浏览器/页面会话的最小 Protocol 接口（默认 CDP 实现）。"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class PageSessionLike(Protocol):
    """页面会话的最小调用面（``cdp.WS``）。"""

    def eval(self, expression: str, await_promise: bool = True):
        """执行 JS 并返回结果。"""
        ...

    def eval_json(self, expression: str):
        """执行返回 JSON 的 JS 并解析为 Python 对象。"""
        ...

    def call(self, method: str, params: dict | None = None) -> dict:
        """发送一条底层命令。"""
        ...

    def wait_for(self, expression: str, timeout: float = 30.0,
                 poll: float = 0.4, desc: str = "") -> bool:
        """轮询 JS 表达式直到为真，返回是否成功。"""
        ...

    def mouse_move(self, x: float, y: float) -> None:
        """移动鼠标到视口坐标。"""
        ...

    def mouse_click(self, x: float, y: float) -> None:
        """在视口坐标处点击。"""
        ...

    def close(self) -> None:
        """结束会话（不关闭标签页）。"""
        ...


@runtime_checkable
class BrowserLike(Protocol):
    """浏览器级最小调用面（``cdp.Browser``）。"""

    def pages(self, url_substr: str | None = None) -> list[dict]:
        """列出标签页（可选的 URL 子串过滤）。"""
        ...

    def find_page(self, url_substr: str) -> dict | None:
        """返回第一个 URL 匹配的标签页。"""
        ...

    def last_page(self, url_substr: str) -> dict | None:
        """返回最后一个 URL 匹配的标签页。"""
        ...

    def create_target(self, url: str = "about:blank", retries: int = 20) -> dict:
        """新建并导航一个标签页，返回其 target 信息。"""
        ...

    def attach(self, target: dict) -> PageSessionLike:
        """连接某个标签页，返回页面会话。"""
        ...

    def close_target(self, target_id: str) -> None:
        """关闭指定标签页（不存在时静默忽略）。"""
        ...
