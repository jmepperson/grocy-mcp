"""Quantity units: turn what a caller says ("2 packages", "8 oz") into a product's stock unit.

Grocy's stock, shopping-list and recipe amounts are all in the product's stock unit. When a product
is bought in one unit and stocked in another (bought by the piece, tracked in ounces), a bare number
is ambiguous, so those products require a unit. Conversions are Grocy's own.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from grocy_mcp.client import GrocyClient
from grocy_mcp.exceptions import GrocyValidationError

# Meaning "the unit this product is bought in".
PACKAGE_WORDS = {"package", "packages", "pkg", "pkgs"}

# Abbreviations and plurals, mapped to one spelling so they match however Grocy names the unit.
ALIASES = {
    "g": "gram",
    "grams": "gram",
    "kg": "kilogram",
    "kilograms": "kilogram",
    "oz": "ounce",
    "ounces": "ounce",
    "lb": "pound",
    "lbs": "pound",
    "pounds": "pound",
    "ml": "milliliter",
    "milliliters": "milliliter",
    "millilitre": "milliliter",
    "millilitres": "milliliter",
    "l": "liter",
    "liters": "liter",
    "litre": "liter",
    "litres": "liter",
    "fl oz": "fluid ounce",
    "floz": "fluid ounce",
    "fluid ounces": "fluid ounce",
    "cups": "cup",
    "tbsp": "tablespoon",
    "tablespoons": "tablespoon",
    "tsp": "teaspoon",
    "teaspoons": "teaspoon",
    "pc": "piece",
    "pcs": "piece",
    "pieces": "piece",
    "packs": "pack",
}


def _canonical(name: str) -> str:
    key = " ".join(str(name).casefold().replace(".", " ").split())
    return ALIASES.get(key, key)


def format_amount(amount: float) -> str:
    """A number without float noise or a trailing '.0'."""
    return f"{round(float(amount), 3):g}"


@dataclass
class ProductUnits:
    """How one product is measured."""

    name: str = ""
    stock_qu: int | None = None
    purchase_qu: int | None = None
    units: dict[int, dict] = field(default_factory=dict)
    factors: dict[int, float] = field(default_factory=dict)  # unit id -> stock units in one

    @property
    def converted(self) -> bool:
        """Bought in one unit, stocked in another."""
        return bool(self.stock_qu and self.purchase_qu and self.stock_qu != self.purchase_qu)

    def label(self, qu_id: int | None, amount: float = 1) -> str:
        unit = self.units.get(qu_id) or {}
        name = unit.get("name") or ""
        return name if amount == 1 else unit.get("name_plural") or name

    def describe(self, stock_amount: float) -> str:
        """'28 Ounces (2 packages)' for a stock-unit amount."""
        if self.stock_qu is None:
            return f"{stock_amount}"
        text = f"{format_amount(stock_amount)} {self.label(self.stock_qu, stock_amount)}".strip()
        size = self.factors.get(self.purchase_qu) if self.converted else None
        if size:
            packages = float(stock_amount) / size
            word = "package" if round(packages, 3) == 1 else "packages"
            text += f" ({format_amount(packages)} {word})"
        return text

    def accepted(self) -> list[str]:
        ids = [self.stock_qu, *self.factors]
        names = [self.label(qu_id) for qu_id in dict.fromkeys(ids)]
        return [n for n in names if n] + (["package"] if self.converted else [])

    def explain(self) -> str:
        text = f"'{self.name}' is stocked in {self.label(self.stock_qu)}"
        if self.converted:
            text += f" and bought in {self.label(self.purchase_qu)}"
            size = self.factors.get(self.purchase_qu)
            if size:
                text += (
                    f" (1 {self.label(self.purchase_qu)} = {format_amount(size)} "
                    f"{self.label(self.stock_qu, size)})"
                )
        return text

    def _factor(self, qu_id: int) -> float | None:
        return 1.0 if qu_id == self.stock_qu else self.factors.get(qu_id)

    def to_stock(self, amount: float | None, unit: str | None) -> float:
        """The amount in the stock unit. No amount means one package (or one stock unit)."""
        if amount is None:
            amount = 1.0
            if unit is None and self.converted:
                unit = "package"
        if unit is None or not str(unit).strip():
            if self.converted:
                raise GrocyValidationError(
                    f"{self.explain()}, so a bare number is ambiguous. Say which unit: "
                    f"{', '.join(self.accepted())}."
                )
            return amount
        wanted = _canonical(unit)
        if wanted in PACKAGE_WORDS:
            qu_id = self.purchase_qu or self.stock_qu
        else:
            matches = [
                qu_id
                for qu_id, row in self.units.items()
                if wanted in {_canonical(row.get(k) or "") for k in ("name", "name_plural")}
            ]
            qu_id = next((m for m in matches if self._factor(m) is not None), None)
        factor = None if qu_id is None else self._factor(qu_id)
        if factor is None:
            raise GrocyValidationError(
                f"{self.explain()}; there is no conversion from '{unit}'. "
                f"Use one of: {', '.join(self.accepted()) or 'the stock unit'}."
            )
        return round(amount * factor, 6)


async def product_units(
    client: GrocyClient, product_id: int, unit: str | None = None
) -> ProductUnits:
    """Load how a product is measured. Conversions are only fetched when they can matter."""
    products = await client.get_objects("products", query=f"id={int(product_id)}")
    row = next((p for p in products if str(p.get("id")) == str(product_id)), None) or {}
    info = ProductUnits(name=row.get("name", f"Product {product_id}"))
    if not row.get("qu_id_stock"):
        return info
    info.stock_qu = int(row["qu_id_stock"])
    info.purchase_qu = int(row.get("qu_id_purchase") or info.stock_qu)
    units = await client.get_objects("quantity_units")
    info.units = {int(u["id"]): u for u in units}
    if info.converted or unit:
        conversions = await client.get_objects(
            "quantity_unit_conversions_resolved", query=f"product_id={int(product_id)}"
        )
        info.factors = {
            int(c["from_qu_id"]): float(c["factor"])
            for c in conversions
            if str(c.get("product_id")) == str(product_id)
            and str(c.get("to_qu_id")) == str(info.stock_qu)
        }
    return info


async def all_product_units(
    client: GrocyClient, products: list[dict] | None = None
) -> dict[int, ProductUnits]:
    """How every product is measured, for listings. Pass products if already loaded."""
    if products is None:
        products = await client.get_objects("products")
    products = [p for p in products if p.get("qu_id_stock")]
    if not products:
        return {}
    units = {int(u["id"]): u for u in await client.get_objects("quantity_units")}
    out = {
        int(p["id"]): ProductUnits(
            name=p.get("name", ""),
            stock_qu=int(p["qu_id_stock"]),
            purchase_qu=int(p.get("qu_id_purchase") or p["qu_id_stock"]),
            units=units,
        )
        for p in products
    }
    if any(info.converted for info in out.values()):
        for c in await client.get_objects("quantity_unit_conversions_resolved"):
            info = out.get(int(c.get("product_id") or 0))
            if info and int(c["to_qu_id"]) == info.stock_qu:
                info.factors[int(c["from_qu_id"])] = float(c["factor"])
    return out
