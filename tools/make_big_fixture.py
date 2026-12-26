"""큰 코드베이스 실측용 합성 결과물 `shopcore` 를 만든다(P4, docs/p4-measurements.md).

도메인 모듈 28개(템플릿으로 찍어 낸다, 줄 수를 채우는 배경)와, 손으로 쓴 inventory·orders 모듈로 구성한다.
orders.cancel_order 는 재고를 되돌리지 않는 버그가 있고, 기존 테스트는 이를 잡지 못한다(상태만 확인한다).
사용: uv run python tools/make_big_fixture.py <대상 폴더>
"""

from __future__ import annotations

import sys
from pathlib import Path

DOMAINS = ["customer", "supplier", "category", "brand", "warehouse", "shipment", "invoice", "payment", "coupon", "review", "wishlist",
           "cart", "address", "carrier", "return_request", "promotion", "tax_rule", "currency", "employee", "department", "ticket",
           "campaign", "bundle", "vendor", "location", "pricebook", "audit_entry", "notification"]

MODULE = '''"""{title} 도메인: 엔티티, 저장소, 서비스."""

from __future__ import annotations

from dataclasses import dataclass, field


class {cls}Error(ValueError):
    """{title} 규칙 위반."""


@dataclass
class {cls}:
    id: int
    name: str
    active: bool = True
    tags: list[str] = field(default_factory=list)
    notes: str = ""

    def validate(self) -> None:
        if self.id <= 0:
            raise {cls}Error("id 는 양수여야 합니다")
        if not self.name.strip():
            raise {cls}Error("이름이 비어 있습니다")
        if len(self.name) > 80:
            raise {cls}Error("이름은 80자 이하여야 합니다")
        if len(set(self.tags)) != len(self.tags):
            raise {cls}Error("태그가 중복되었습니다")

    def label(self) -> str:
        return f"#{{self.id}} {{self.name}}" + ("" if self.active else " (비활성)")


class {cls}Repository:
    def __init__(self) -> None:
        self._items: dict[int, {cls}] = {{}}
        self._next = 1

    def next_id(self) -> int:
        n = self._next
        self._next += 1
        return n

    def add(self, item: {cls}) -> {cls}:
        item.validate()
        if item.id in self._items:
            raise {cls}Error(f"이미 있는 id: {{item.id}}")
        self._items[item.id] = item
        return item

    def get(self, item_id: int) -> {cls}:
        try:
            return self._items[item_id]
        except KeyError:
            raise {cls}Error(f"없는 id: {{item_id}}") from None

    def remove(self, item_id: int) -> None:
        self.get(item_id)
        del self._items[item_id]

    def all(self) -> list[{cls}]:
        return sorted(self._items.values(), key=lambda i: i.id)

    def active(self) -> list[{cls}]:
        return [i for i in self.all() if i.active]

    def count(self) -> int:
        return len(self._items)

    def find_by_tag(self, tag: str) -> list[{cls}]:
        return [i for i in self.all() if tag in i.tags]

    def find_by_name(self, text: str) -> list[{cls}]:
        needle = text.casefold()
        return [i for i in self.all() if needle in i.name.casefold()]


class {cls}Service:
    def __init__(self, repo: {cls}Repository | None = None) -> None:
        self.repo = repo or {cls}Repository()

    def create(self, name: str, tags: list[str] | None = None, notes: str = "") -> {cls}:
        item = {cls}(self.repo.next_id(), name.strip(), True, list(tags or []), notes)
        return self.repo.add(item)

    def rename(self, item_id: int, name: str) -> {cls}:
        item = self.repo.get(item_id)
        old = item.name
        item.name = name.strip()
        try:
            item.validate()
        except {cls}Error:
            item.name = old
            raise
        return item

    def deactivate(self, item_id: int) -> {cls}:
        item = self.repo.get(item_id)
        item.active = False
        return item

    def activate(self, item_id: int) -> {cls}:
        item = self.repo.get(item_id)
        item.active = True
        return item

    def add_tag(self, item_id: int, tag: str) -> {cls}:
        item = self.repo.get(item_id)
        tag = tag.strip().lower()
        if not tag:
            raise {cls}Error("빈 태그")
        if tag not in item.tags:
            item.tags.append(tag)
        return item

    def remove_tag(self, item_id: int, tag: str) -> {cls}:
        item = self.repo.get(item_id)
        tag = tag.strip().lower()
        if tag in item.tags:
            item.tags.remove(tag)
        return item

    def search(self, text: str = "", tag: str | None = None, only_active: bool = True) -> list[{cls}]:
        rows = self.repo.active() if only_active else self.repo.all()
        if text:
            needle = text.casefold()
            rows = [r for r in rows if needle in r.name.casefold()]
        if tag:
            rows = [r for r in rows if tag in r.tags]
        return rows

    def summary(self) -> dict:
        rows = self.repo.all()
        return {{"total": len(rows), "active": sum(1 for r in rows if r.active), "tags": sorted({{t for r in rows for t in r.tags}})}}

    def export_rows(self) -> list[dict]:
        return [{{"id": r.id, "name": r.name, "active": r.active, "tags": list(r.tags), "notes": r.notes}} for r in self.repo.all()]

    def import_rows(self, rows: list[dict]) -> int:
        added = 0
        for row in rows:
            item = {cls}(int(row["id"]), str(row["name"]), bool(row.get("active", True)), list(row.get("tags", [])), str(row.get("notes", "")))
            self.repo.add(item)
            added += 1
        return added
'''

TEST = '''import pytest

from shopcore.{mod} import {cls}Error, {cls}Service


def test_create_and_get():
    s = {cls}Service()
    a = s.create("  첫째 ", ["x"])
    assert a.id == 1 and a.name == "첫째" and s.repo.get(1) is a


def test_validation():
    s = {cls}Service()
    with pytest.raises({cls}Error):
        s.create("   ")
    with pytest.raises({cls}Error):
        s.create("x" * 81)


def test_rename_rolls_back_on_error():
    s = {cls}Service()
    a = s.create("이름")
    with pytest.raises({cls}Error):
        s.rename(a.id, " ")
    assert a.name == "이름"


def test_active_flags_and_search():
    s = {cls}Service()
    a, b = s.create("사과"), s.create("배")
    s.deactivate(a.id)
    assert [i.id for i in s.search()] == [b.id]
    assert [i.id for i in s.search(only_active=False)] == [a.id, b.id]
    assert [i.id for i in s.search("배")] == [b.id]


def test_tags():
    s = {cls}Service()
    a = s.create("a")
    s.add_tag(a.id, " Red ")
    s.add_tag(a.id, "red")
    assert a.tags == ["red"] and s.search(tag="red") == [a]
    s.remove_tag(a.id, "red")
    assert a.tags == []


def test_export_import_roundtrip():
    s = {cls}Service()
    s.create("a", ["t"])
    s.create("b")
    t = {cls}Service()
    assert t.import_rows(s.export_rows()) == 2
    assert t.summary()["total"] == 2
'''

INVENTORY = '''"""재고 관리."""

from __future__ import annotations


class InventoryError(ValueError):
    pass


class Inventory:
    def __init__(self) -> None:
        self._stock: dict[str, int] = {}

    def add_stock(self, sku: str, qty: int) -> int:
        if qty <= 0:
            raise InventoryError("수량은 양수여야 합니다")
        self._stock[sku] = self._stock.get(sku, 0) + qty
        return self._stock[sku]

    def available(self, sku: str) -> int:
        return self._stock.get(sku, 0)

    def reserve(self, sku: str, qty: int) -> int:
        if qty <= 0:
            raise InventoryError("수량은 양수여야 합니다")
        if self.available(sku) < qty:
            raise InventoryError(f"재고 부족: {sku} (요청 {qty}, 보유 {self.available(sku)})")
        self._stock[sku] -= qty
        return self._stock[sku]

    def snapshot(self) -> dict[str, int]:
        return dict(self._stock)
'''

ORDERS = '''"""주문 처리: 생성, 결제, 취소."""

from __future__ import annotations

from dataclasses import dataclass, field

from .inventory import Inventory


class OrderError(ValueError):
    pass


@dataclass
class Order:
    id: int
    lines: dict[str, int]
    status: str = "created"  # created -> paid -> shipped, 또는 cancelled
    refunded: bool = False
    history: list[str] = field(default_factory=list)


class OrderService:
    def __init__(self, inventory: Inventory) -> None:
        self.inventory = inventory
        self._orders: dict[int, Order] = {}
        self._next = 1

    def place(self, lines: dict[str, int]) -> Order:
        if not lines:
            raise OrderError("주문 항목이 없습니다")
        for sku, qty in lines.items():  # 먼저 전부 확인한 뒤 예약한다
            if self.inventory.available(sku) < qty:
                raise OrderError(f"재고 부족: {sku}")
        for sku, qty in lines.items():
            self.inventory.reserve(sku, qty)
        order = Order(self._next, dict(lines))
        order.history.append("created")
        self._orders[order.id] = order
        self._next += 1
        return order

    def get(self, order_id: int) -> Order:
        try:
            return self._orders[order_id]
        except KeyError:
            raise OrderError(f"없는 주문: {order_id}") from None

    def pay(self, order_id: int) -> Order:
        order = self.get(order_id)
        if order.status != "created":
            raise OrderError(f"결제할 수 없는 상태: {order.status}")
        order.status = "paid"
        order.history.append("paid")
        return order

    def ship(self, order_id: int) -> Order:
        order = self.get(order_id)
        if order.status != "paid":
            raise OrderError(f"배송할 수 없는 상태: {order.status}")
        order.status = "shipped"
        order.history.append("shipped")
        return order

    def cancel_order(self, order_id: int) -> Order:
        order = self.get(order_id)
        if order.status == "shipped":
            raise OrderError("이미 배송된 주문은 취소할 수 없습니다")
        if order.status == "paid":
            order.refunded = True
        order.status = "cancelled"
        order.history.append("cancelled")
        return order
'''

ORDER_TEST = '''import pytest

from shopcore.inventory import Inventory
from shopcore.orders import OrderError, OrderService


def make():
    inv = Inventory()
    inv.add_stock("A", 10)
    inv.add_stock("B", 5)
    return inv, OrderService(inv)


def test_place_reserves_stock():
    inv, svc = make()
    svc.place({"A": 3, "B": 1})
    assert inv.snapshot() == {"A": 7, "B": 4}


def test_place_checks_everything_first():
    inv, svc = make()
    with pytest.raises(OrderError):
        svc.place({"A": 3, "B": 99})
    assert inv.snapshot() == {"A": 10, "B": 5}


def test_pay_and_ship():
    _, svc = make()
    o = svc.place({"A": 1})
    svc.pay(o.id)
    assert svc.ship(o.id).status == "shipped"


def test_cancel_sets_status_and_refunds_paid():
    _, svc = make()
    o = svc.place({"A": 1})
    assert svc.cancel_order(o.id).status == "cancelled"
    p = svc.place({"A": 1})
    svc.pay(p.id)
    assert svc.cancel_order(p.id).refunded is True


def test_cannot_cancel_shipped():
    _, svc = make()
    o = svc.place({"A": 1})
    svc.pay(o.id)
    svc.ship(o.id)
    with pytest.raises(OrderError):
        svc.cancel_order(o.id)
'''

PYPROJECT = '''[project]
name = "shopcore"
version = "0.1.0"
description = "Small shop back-office library (synthetic fixture)"
requires-python = ">=3.10"
dependencies = []

[dependency-groups]
dev = ["pytest"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["shopcore"]

[tool.pytest.ini_options]
pythonpath = ["."]
'''


def build(dest: Path) -> None:
    pkg, tests = dest / "shopcore", dest / "tests"
    pkg.mkdir(parents=True, exist_ok=True)
    tests.mkdir(parents=True, exist_ok=True)

    def put(path: Path, text: str) -> None:
        path.write_text(text, encoding="utf-8", newline="\n")

    put(pkg / "__init__.py", '"""shopcore: 쇼핑몰 백오피스 라이브러리(합성 시험 결과물)."""\n')
    for name in DOMAINS:
        cls = "".join(p.capitalize() for p in name.split("_"))
        put(pkg / f"{name}.py", MODULE.format(cls=cls, title=name.replace("_", " ")))
        put(tests / f"test_{name}.py", TEST.format(cls=cls, mod=name))
    put(pkg / "inventory.py", INVENTORY)
    put(pkg / "orders.py", ORDERS)
    put(tests / "test_orders.py", ORDER_TEST)
    put(dest / "pyproject.toml", PYPROJECT)
    put(dest / "README.md", "# shopcore\n\n쇼핑몰 백오피스 라이브러리(합성 시험 결과물). 도메인 모듈 28개와 inventory·orders.\n")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("사용: python tools/make_big_fixture.py <대상 폴더>")
    out = Path(sys.argv[1])
    build(out)
    lines = sum(len(p.read_text(encoding="utf-8").splitlines()) for p in out.rglob("*.py"))
    print(f"{out} 에 만들었습니다(파이썬 {lines}줄)")
