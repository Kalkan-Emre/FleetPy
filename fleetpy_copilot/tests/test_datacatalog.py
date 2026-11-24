"""Tests for session/datacatalog.py — data/-backed field discovery."""
from fleetpy_copilot.session import datacatalog


def test_networks_and_demands_discovered():
    nets = datacatalog.networks()
    dmds = datacatalog.demands()
    # the repo ships these example data dirs
    assert "example_network" in nets
    assert "example_demand" in dmds


def test_vehicle_types_are_csv_stems():
    vts = datacatalog.vehicle_types()
    assert "default_vehtype" in vts
    assert all(not v.endswith(".csv") for v in vts)  # stems, no extension


def test_rq_files_conditional_on_demand_and_network():
    # the real matched path: data/demand/example_demand/matched/example_network/
    files = datacatalog.rq_files("example_demand", "example_network")
    assert files and all(f.endswith(".csv") for f in files)
    assert "example_100.csv" in files
    # missing either -> empty (the conditional field can't be offered yet)
    assert datacatalog.rq_files("", "example_network") == []
    assert datacatalog.rq_files("example_demand", "") == []
    # a nonexistent pair -> empty, never raises
    assert datacatalog.rq_files("nope", "nope") == []


def test_options_for_handles_conditional_rq_file():
    # before demand+network -> no options
    assert datacatalog.options_for("rq_file", {}) == []
    # with both -> real files
    opts = datacatalog.options_for(
        "rq_file", {"demand_name": "example_demand", "network_name": "example_network"})
    assert "example_100.csv" in opts


def test_options_for_unconditional_fields():
    assert "example_network" in datacatalog.options_for("network_name", {})
    assert "example_demand" in datacatalog.options_for("demand_name", {})
    # a non-file-backed field -> empty
    assert datacatalog.options_for("random_seed", {}) == []


def test_catalog_is_static_and_cached():
    c1 = datacatalog.catalog()
    c2 = datacatalog.catalog()
    assert c1 is c2  # lru_cache -> same object
    assert "example_network" in c1["network_name"]
    assert "rq_file_by_demand_network" in c1
    # the conditional map is nested demand -> network -> files
    rq = c1["rq_file_by_demand_network"]
    assert rq.get("example_demand", {}).get("example_network")


def test_missing_data_dir_is_empty_not_error(monkeypatch):
    monkeypatch.setattr(datacatalog, "DATA_DIR", "/nonexistent/path/xyz")
    assert datacatalog.networks() == []
    assert datacatalog.rq_files("a", "b") == []
