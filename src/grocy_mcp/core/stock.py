"""Core stock management functions for Grocy."""

from __future__ import annotations

from grocy_mcp.client import GrocyClient
from grocy_mcp.core.resolve import resolve_location, resolve_product, resolve_store
from grocy_mcp.core.units import all_product_units, product_units


async def stock_overview(client: GrocyClient) -> str:
    """Return a formatted overview of current stock."""
    items = await client.get_stock()
    if not items:
        return "No stock found."
    measures = await all_product_units(client)
    lines = ["Current stock:"]
    for item in items:
        product = item.get("product") or {}
        name = product.get("name", f"Product {item.get('product_id')}")
        amount = item.get("amount", 0)
        measure = measures.get(int(item.get("product_id") or 0))
        shown = measure.describe(amount) if measure else amount
        lines.append(f"  [{item.get('product_id', '?')}] {name} — {shown}")
    return "\n".join(lines)


async def stock_expiring(client: GrocyClient) -> str:
    """Return products that are expiring soon or already expired."""
    volatile = await client.get_volatile_stock()
    expiring = volatile.get("expiring_products", [])
    expired = volatile.get("expired_products", [])
    missing = volatile.get("missing_products", [])

    lines = []

    if expiring:
        lines.append("Expiring soon:")
        for item in expiring:
            product = item.get("product") or {}
            name = product.get("name", f"Product {item.get('product_id')}")
            lines.append(f"  {name}")

    if expired:
        lines.append("Expired:")
        for item in expired:
            product = item.get("product") or {}
            name = product.get("name", f"Product {item.get('product_id')}")
            lines.append(f"  {name}")

    if missing:
        lines.append("Missing (below min stock):")
        for item in missing:
            product = item.get("product") or {}
            name = product.get("name", f"Product {item.get('product_id')}")
            lines.append(f"  {name}")

    if not lines:
        return "No expiring, expired, or missing products found."

    return "\n".join(lines)


async def stock_product_info(client: GrocyClient, product: str) -> str:
    """Return detailed stock information for a specific product."""
    product_id = await resolve_product(client, product)
    info = await client.get_stock_product(product_id)

    product_data = info.get("product") or {}
    name = product_data.get("name", f"Product {product_id}")
    amount = info.get("stock_amount", 0)
    best_before = info.get("next_best_before_date", "unknown")
    measure = await product_units(client, product_id)
    shown = measure.describe(amount) if measure.stock_qu else amount
    text = f"Product: {name}\n  In stock: {shown}\n  Next best before: {best_before}"
    if measure.converted:
        text += f"\n  Units: {measure.explain()}. Give a unit with every amount."
    return text


async def stock_add(
    client: GrocyClient,
    product: str,
    amount: float,
    price: float | None = None,
    location: str | int | None = None,
    store: str | int | None = None,
    best_before_date: str | None = None,
    purchased_date: str | None = None,
    note: str | None = None,
    unit: str | None = None,
) -> str:
    """Add stock for a product, optionally recording purchase price and location."""
    product_id = await resolve_product(client, product)
    measure = await product_units(client, product_id, unit)
    amount = measure.to_stock(amount, unit)
    data: dict = {}
    if price is not None:
        data["price"] = price
    if location is not None:
        data["location_id"] = await resolve_location(client, location)
    if store is not None:
        data["shopping_location_id"] = await resolve_store(client, store)
    if best_before_date is not None:
        data["best_before_date"] = best_before_date
    if purchased_date is not None:
        data["purchased_date"] = purchased_date
    if note is not None:
        data["note"] = note

    await client.add_stock(product_id, amount, **data)

    detail = f" at {price:g}" if price is not None else ""
    detail += f" ({location})" if location is not None else ""
    return f"Added {measure.describe(amount)} of '{product}' to stock{detail}."


async def stock_consume(
    client: GrocyClient, product: str, amount: float, unit: str | None = None, **kwargs
) -> str:
    """Consume stock for a product."""
    product_id = await resolve_product(client, product)
    measure = await product_units(client, product_id, unit)
    amount = measure.to_stock(amount, unit)
    await client.consume_stock(product_id, amount, **kwargs)
    return f"Consumed {measure.describe(amount)} of '{product}' from stock."


async def stock_transfer(
    client: GrocyClient, product: str, amount: float, to_location: str, unit: str | None = None
) -> str:
    """Transfer stock to a different location."""
    product_id = await resolve_product(client, product)
    measure = await product_units(client, product_id, unit)
    amount = measure.to_stock(amount, unit)
    location_id = await resolve_location(client, to_location)
    await client.transfer_stock(product_id, amount, location_id)
    return f"Transferred {measure.describe(amount)} of '{product}' to location '{to_location}'."


async def stock_inventory(
    client: GrocyClient, product: str, new_amount: float, unit: str | None = None
) -> str:
    """Set the stock amount for a product via inventory."""
    product_id = await resolve_product(client, product)
    measure = await product_units(client, product_id, unit)
    # Zero is zero in any unit.
    new_amount = measure.to_stock(new_amount, unit) if new_amount else new_amount
    await client.inventory_stock(product_id, new_amount)
    return f"Inventory updated: '{product}' set to {measure.describe(new_amount)}."


async def stock_open(
    client: GrocyClient, product: str, amount: float | None = None, unit: str | None = None
) -> str:
    """Mark stock as opened. Without an amount: one package (or one stock unit)."""
    product_id = await resolve_product(client, product)
    measure = await product_units(client, product_id, unit)
    amount = measure.to_stock(amount, unit)
    await client.open_stock(product_id, amount)
    return f"Opened {measure.describe(amount)} of '{product}'."


async def stock_search(client: GrocyClient, query: str) -> str:
    """Search for products by name or barcode."""
    products = await client.get_objects("products")
    query_lower = query.lower()
    matches = [p for p in products if query_lower in p.get("name", "").lower()]

    barcodes = await client.get_objects("product_barcodes")
    barcode_ids = {b["product_id"] for b in barcodes if query_lower in b.get("barcode", "").lower()}
    for p in products:
        if p["id"] in barcode_ids and p not in matches:
            matches.append(p)

    if not matches:
        return f"No products found matching '{query}'."

    lines = [f"Products matching '{query}':"]
    for p in matches:
        lines.append(f"  [{p['id']}] {p.get('name', '?')}")
    return "\n".join(lines)


async def stock_barcode_lookup(client: GrocyClient, barcode: str) -> str:
    """Look up stock information by barcode."""
    info = await client.get_stock_by_barcode(barcode)
    product = info.get("product") or {}
    name = product.get("name", f"Barcode {barcode}")
    amount = info.get("stock_amount", 0)
    if product.get("id"):
        measure = await product_units(client, product["id"])
        if measure.stock_qu:
            amount = measure.describe(amount)
    return f"Barcode {barcode}: {name} — {amount} in stock."
