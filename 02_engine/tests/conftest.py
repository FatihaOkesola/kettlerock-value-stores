import pytest
from kettlerock_engine.config import load_config
from kettlerock_engine.params import Params
from kettlerock_engine.build import build_structure


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def params(cfg):
    return Params(cfg.calibrated_parameters, cfg.calibrated_vectors)


@pytest.fixture(scope="session")
def tables(cfg):
    return build_structure(cfg)


# A public test seed, never the private one: used to build a full world and traffic history for tests
TEST_SEED = "0123456789abcdef" * 4


@pytest.fixture(scope="session")
def test_sealed_bytes(params, tables):
    from kettlerock_engine.world import draw_world
    return draw_world(TEST_SEED, params, tables)


@pytest.fixture(scope="session")
def traffic_components(cfg, params, tables, test_sealed_bytes):
    from kettlerock_engine.traffic import build_traffic
    return build_traffic(cfg, params, tables, TEST_SEED, test_sealed_bytes, keep_components=True)


@pytest.fixture(scope="session")
def traffic_table(cfg, params, tables, test_sealed_bytes):
    from kettlerock_engine.traffic import build_traffic
    return build_traffic(cfg, params, tables, TEST_SEED, test_sealed_bytes)


@pytest.fixture(scope="session")
def sales_components(cfg, params, tables, traffic_components, test_sealed_bytes):
    from kettlerock_engine.sales import generate_sales
    return generate_sales(cfg, params, tables, traffic_components, TEST_SEED, test_sealed_bytes)


@pytest.fixture(scope="session")
def inventory_components(cfg, params, tables, traffic_components, sales_components, test_sealed_bytes):
    from kettlerock_engine.inventory import generate_inventory
    from kettlerock_engine.traffic import read_sealed
    from kettlerock_engine.world import seed_from_hex
    return generate_inventory(cfg, params, tables, traffic_components, sales_components, seed_from_hex(TEST_SEED),
                              read_sealed(test_sealed_bytes).events)


@pytest.fixture(scope="session")
def finance_components(cfg, params, tables, traffic_components, sales_components, inventory_components):
    from kettlerock_engine.finance import generate_finance
    return generate_finance(cfg, params, tables, traffic_components, sales_components, inventory_components)


@pytest.fixture(scope="session")
def actual_history(traffic_components, sales_components, inventory_components, finance_components, tables):
    from kettlerock_engine.sales import publish
    from kettlerock_engine import inventory as INV
    i = inventory_components
    out = INV.add_cost_columns(publish(traffic_components, sales_components, tables), i["context"], i["ledger"],
                               traffic_components, sales_components)
    out["fact_inventory_month"] = INV.publish_inventory(i["context"], i["ledger"], tables)
    out["fact_cost_history"] = i["cost_history"]
    from kettlerock_engine.finance import publish_finance
    out.update(publish_finance(finance_components, tables))
    return out


@pytest.fixture(scope="session")
def plan_results(cfg, params, tables, actual_history):
    from kettlerock_engine.plans import generate_plans
    return generate_plans(cfg, params, {**tables, **actual_history})


@pytest.fixture(scope="session")
def history(cfg, params, tables, actual_history, plan_results):
    import pandas as pd
    from kettlerock_engine.plans import publish_plans
    out = dict(actual_history)
    planned = publish_plans(plan_results, {**tables, **actual_history}, cfg, params)
    for name in ("fact_pnl_month", "fact_cash_debt_month", "fact_capex_month"):
        out[name] = pd.concat([out[name], planned.pop(name)], ignore_index=True)
    out.update(planned)
    from kettlerock_engine.build import build_dim_capex_project
    out["dim_capex_project"] = build_dim_capex_project(out["fact_capex_month"], params)
    return out


@pytest.fixture(scope="session")
def dictionary(cfg):
    from kettlerock_engine.outputs import load_dictionary
    return load_dictionary(cfg.structure_dir)


@pytest.fixture(scope="session")
def staged(tmp_path_factory, tables, history, dictionary):
    """The test world written by the canonical writer, as the release gate sees it."""
    from kettlerock_engine.outputs import write_table, write_manifest
    from kettlerock_engine.checks import load_staged
    d = tmp_path_factory.mktemp("staged")
    every = {**tables, **history}
    names = sorted(every)
    write_manifest([write_table(every[n], n, d, dictionary) for n in names], d)
    return d, names, load_staged(d, names)


# A second public seed whose world includes a seasonal sell-through miss (Halloween 2024)
MISS_SEED = "0" * 63 + "1"


@pytest.fixture(scope="session")
def miss_world(cfg, params, tables):
    from kettlerock_engine.world import draw_world
    from kettlerock_engine.traffic import build_traffic
    from kettlerock_engine.sales import generate_sales
    sb = draw_world(MISS_SEED, params, tables)
    f = build_traffic(cfg, params, tables, MISS_SEED, sb, keep_components=True)
    return f, generate_sales(cfg, params, tables, f, MISS_SEED, sb), sb
