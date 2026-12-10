"""Command-line entry point: python -m kettlerock_engine.build

Builds the structure tables (Milestone 1) and, once the world is sealed and the seal
verifies, the trading history (Milestone 3 onward): traffic, sales, cost of goods and
inventory, then costs, capital and cash, then the plan versions. Every table is written as a canonical CSV with its hash and row count in
manifest.csv.
"""
from .config import load_config
from .params import Params
from .outputs import write_table, write_manifest
from . import calendar, structure


def build_structure(cfg=None):
    cfg = cfg or load_config()
    params = Params(cfg.calibrated_parameters, cfg.calibrated_vectors)
    dim_store = structure.build_dim_store(cfg.structure_dir, params)
    dim_product = structure.build_dim_product(cfg.structure_dir)
    return {
        "dim_date": calendar.build_dim_date(cfg.first_fiscal_year, cfg.last_fiscal_year),
        "dim_holiday": calendar.build_dim_holiday(cfg.structure_dir, cfg.first_fiscal_year, cfg.last_fiscal_year),
        "dim_store": dim_store,
        "dim_market": structure.build_dim_market(dim_store),
        "dim_product": dim_product,
        "fact_cost_history": structure.build_fact_cost_history(dim_product),
        "dim_account": structure.build_dim_account(),
        "dim_scenario": structure.build_dim_scenario(cfg.structure_dir),
        "dim_debt_facility": structure.build_dim_debt_facility(params),
    }


def build_history(cfg, params, tables) -> dict:
    """Trading history. Refuses to run unless the seal verifies (Milestone 2)."""
    from .seal import verify_seal, SEED_FILE, SEALED_FILE
    from .traffic import build_traffic
    from .sales import generate_sales, publish
    m = verify_seal(cfg)
    seed_hex = (cfg.sealed_dir / SEED_FILE).read_text(encoding="ascii").strip()
    sealed_bytes = (cfg.sealed_dir / SEALED_FILE).read_bytes()
    for w in m["warnings"]:
        print(f"Note: {w}.")
    return build_history_from(cfg, params, tables, seed_hex, sealed_bytes)


def build_history_from(cfg, params, tables, seed_hex: str, sealed_bytes: bytes) -> dict:
    """Traffic (Milestone 3), sales (Milestone 4), cost of goods and inventory (Milestone 5), costs, capital and
    cash (Milestone 6), and the plan versions (Milestone 7)."""
    from .traffic import build_traffic, read_sealed
    from .sales import generate_sales, publish
    from .world import seed_from_hex
    from . import inventory, finance
    traffic = build_traffic(cfg, params, tables, seed_hex, sealed_bytes, keep_components=True)
    sales = generate_sales(cfg, params, tables, traffic, seed_hex, sealed_bytes)
    inv = inventory.generate_inventory(cfg, params, tables, traffic, sales, seed_from_hex(seed_hex),
                                       read_sealed(sealed_bytes).events)
    out = inventory.add_cost_columns(publish(traffic, sales, tables), inv["context"], inv["ledger"], traffic, sales)
    out["fact_inventory_month"] = inventory.publish_inventory(inv["context"], inv["ledger"], tables)
    out["fact_cost_history"] = inv["cost_history"]
    out.update(finance.publish_finance(finance.generate_finance(cfg, params, tables, traffic, sales, inv), tables))
    # plan versions (Milestone 7): each built only from a frozen snapshot of the published tables
    import pandas as pd
    from . import plans
    published = {**tables, **out}
    planned = plans.publish_plans(plans.generate_plans(cfg, params, published), published, cfg, params)
    for name in ("fact_pnl_month", "fact_cash_debt_month", "fact_capex_month"):
        out[name] = pd.concat([out[name], planned.pop(name)], ignore_index=True)
    out.update(planned)
    return out


def main():
    cfg = load_config()
    tables = build_structure(cfg)
    params = Params(cfg.calibrated_parameters, cfg.calibrated_vectors)
    try:
        tables.update(build_history(cfg, params, tables))
    except FileNotFoundError:
        print("Not sealed yet: built the structure tables only.")
    entries = [write_table(df, name, cfg.output_dir) for name, df in tables.items()]
    manifest = write_manifest(entries, cfg.output_dir)
    for e in entries:
        print(f"{e['file']:<28}{e['rows']:>8} rows  {e['sha256'][:12]}")
    print(f"Manifest: {manifest}")


if __name__ == "__main__":
    main()
