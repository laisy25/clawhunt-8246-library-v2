"""v1 测试用的小工具：通过公开接口造数（不直接写库）。"""
from __future__ import annotations


def make_member(client, card_no: str = "S-001", name: str = "测试读者", tier: str = "student") -> dict:
    resp = client.post("/api/admin/members", json={"card_no": card_no, "name": name, "tier": tier})
    assert resp.status_code == 201, resp.text
    return resp.json()


def make_book(
    client,
    isbn: str = "978-0-0000-0001-1",
    title: str = "测试书目",
    author: str = "测试作者",
    category: str = "文学",
    copies: int = 1,
) -> dict:
    resp = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "author": author, "category": category, "copies": copies},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def find_member(client, card_no: str) -> dict:
    items = client.get("/api/members").json()["items"]
    for item in items:
        if item["card_no"] == card_no:
            return item
    raise AssertionError(f"未找到读者 {card_no}")


def find_book(client, isbn: str) -> dict:
    items = client.get("/api/books").json()["items"]
    for item in items:
        if item["isbn"] == isbn:
            return item
    raise AssertionError(f"未找到书目 {isbn}")
