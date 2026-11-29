"""Core shopping list management functions for Grocy."""

from __future__ import annotations

from grocy_mcp.client import GrocyClient
from grocy_mcp.core.resolve import resolve_product
from grocy_mcp.core.units import ProductUnits, all_product_units, product_units
from grocy_mcp.exceptions import GrocyValidationError


async def _product_name_map(client: GrocyClient) -> dict[int, str]:
    """Return a mapping of product_id -> product name."""
    products = await client.get_objects("products")
    return {p["id"]: p.get("name", f"Product {p['id']}") for p in products}


async def _item_units(client: GrocyClient, item_id: int, unit: str | None) -> ProductUnits:
    """Units of the product on a shopping list row; empty for a row without a product."""
    rows = await client.get_objects("shopping_list", query=f"id={int(item_id)}")
    row = next((r for r in rows if str(r.get("id")) == str(item_id)), None) or {}
    if not row.get("product_id"):
        return ProductUnits()
    return await product_units(client, row["product_id"], unit)


async def shopping_list_view(client: GrocyClient, list_id: int = 1) -> str:
    """Return a formatted view of the shopping list."""
    items = await client.get_shopping_list(list_id)
    if not items:
        return "No shopping list items found."

    name_map = await _product_name_map(client)

    measures = await all_product_units(client)
    lines = [f"Shopping list #{list_id}:"]
    for item in items:
        product_id = item.get("product_id")
        name = name_map.get(product_id, f"Product {product_id}")
        amount = item.get("amount", 1)
        note = item.get("note")
        measure = measures.get(int(product_id or 0))
        shown = measure.describe(amount) if measure else amount
        line = f"  [{item['id']}] {name} — {shown}"
        if note:
            line += f" ({note})"
        lines.append(line)

    return "\n".join(lines)


async def shopping_list_add(
    client: GrocyClient,
    product: str,
    amount: float | None = None,
    list_id: int = 1,
    note: str | None = None,
    unit: str | None = None,
) -> str:
    """Add a product to the shopping list. Without an amount: one package (or one stock unit)."""
    product_id = await resolve_product(client, product)
    measure = await product_units(client, product_id, unit)
    amount = measure.to_stock(amount, unit)
    item_id = await client.add_shopping_list_item(product_id, amount, list_id, note)
    return f"Added {measure.describe(amount)} of '{product}' to shopping list (item ID {item_id})."


async def shopping_list_update(client: GrocyClient, item_id: int, data: dict) -> str:
    """Update a shopping list item by its ID. An "amount" may come with a "unit"."""
    data = dict(data)
    unit = data.pop("unit", None)
    if "amount" in data:
        if data.get("product_id"):
            measure = await product_units(client, data["product_id"], unit)
        else:
            measure = await _item_units(client, item_id, unit)
        data["amount"] = measure.to_stock(float(data["amount"]), unit)
    elif unit is not None:
        raise GrocyValidationError('"unit" only applies together with "amount"')
    await client.update_shopping_list_item(item_id, data)
    return f"Shopping list item {item_id} updated."


async def shopping_list_set_amount(
    client: GrocyClient, item_id: int, amount: float, unit: str | None = None
) -> str:
    """Set the amount for a shopping list item."""
    measure = await _item_units(client, item_id, unit)
    amount = measure.to_stock(amount, unit)
    await client.update_shopping_list_item(item_id, {"amount": amount})
    return f"Shopping list item {item_id} amount set to {measure.describe(amount)}."


async def shopping_list_set_note(client: GrocyClient, item_id: int, note: str) -> str:
    """Set or update the note for a shopping list item."""
    await client.update_shopping_list_item(item_id, {"note": note})
    return f"Shopping list item {item_id} note set to '{note}'."


async def shopping_list_remove(client: GrocyClient, item_id: int) -> str:
    """Remove a shopping list item by its ID."""
    await client.remove_shopping_list_item(item_id)
    return f"Shopping list item {item_id} removed."


async def shopping_list_clear(client: GrocyClient, list_id: int = 1) -> str:
    """Clear all items from a shopping list."""
    await client.clear_shopping_list(list_id)
    return f"Shopping list #{list_id} cleared."


async def shopping_list_add_missing(client: GrocyClient, list_id: int = 1) -> str:
    """Add missing products (below min stock) to the shopping list."""
    await client.add_missing_products_to_shopping_list(list_id)
    return f"Missing products added to shopping list #{list_id}."
