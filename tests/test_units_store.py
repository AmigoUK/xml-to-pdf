"""Settings and remembered factors: saved beside the app, never lost quietly."""

from decimal import Decimal

import pytest

import mapping
import paths
from units import (
    FactorStore, Settings, clean_base_units, factor_key, load_settings, save_settings,
)


def test_missing_settings_file_means_defaults(tmp_path):
    s = load_settings(str(tmp_path / "settings.json"))
    assert s.base_units == ["l", "m", "kg", "szt"]
    assert s.error == ""


def test_settings_round_trip(tmp_path):
    path = str(tmp_path / "settings.json")
    save_settings(Settings(["kg", "pcs"]), path)
    assert load_settings(path).base_units == ["kg", "pcs"]


@pytest.mark.parametrize("content", ["{not json", "[]", '{"base_units": "kg"}',
                                     '{"base_units": []}', '{"base_units": [1, 2]}'])
def test_a_corrupt_settings_file_is_reported_and_left_alone(tmp_path, content):
    path = tmp_path / "settings.json"
    path.write_text(content, encoding="utf-8")
    s = load_settings(str(path))
    assert s.base_units == ["l", "m", "kg", "szt"]
    assert s.error
    assert path.read_text(encoding="utf-8") == content


def test_clean_base_units():
    assert clean_base_units([" kg ", "KG", "", "szt"]) == ["kg", "szt"]
    with pytest.raises(ValueError):
        clean_base_units(["", " "])


def test_factor_round_trip(tmp_path):
    path = str(tmp_path / "unit_factors.json")
    store = FactorStore(path)
    assert store.set("GB 111", "PC-0001", "box", Decimal("12"), "szt") is True
    store.save()
    assert FactorStore(path).get("GB 111", "PC-0001", "box") == (Decimal("12"), "szt")


def test_factor_keys_ignore_case_and_padding(tmp_path):
    store = FactorStore(str(tmp_path / "f.json"))
    store.set("GB 111", "PC-0001", "box", Decimal("0.5"), "kg")
    assert store.get(" gb 111 ", "pc-0001", "BOX") == (Decimal("0.5"), "kg")


def test_another_supplier_or_unit_does_not_match(tmp_path):
    store = FactorStore(str(tmp_path / "f.json"))
    store.set("GB 111", "PC-0001", "box", Decimal("12"), "szt")
    assert store.get("GB 222", "PC-0001", "box") is None
    assert store.get("GB 111", "PC-0001", "pkt") is None
    assert store.get("GB 111", "PC-0002", "box") is None


@pytest.mark.parametrize("supplier, code", [("GB 111", ""), ("", "PC-1"), ("GB 111", "  ")])
def test_without_a_supplier_or_code_nothing_is_remembered(tmp_path, supplier, code):
    store = FactorStore(str(tmp_path / "f.json"))
    assert factor_key(supplier, code, "box") is None
    assert store.set(supplier, code, "box", Decimal("12"), "szt") is False
    assert store.get(supplier, code, "box") is None


def test_a_later_factor_replaces_the_earlier_one(tmp_path):
    store = FactorStore(str(tmp_path / "f.json"))
    store.set("GB 111", "PC-1", "box", Decimal("12"), "szt")
    store.set("GB 111", "PC-1", "box", Decimal("24"), "szt")
    assert store.get("GB 111", "PC-1", "box") == (Decimal("24"), "szt")


@pytest.mark.parametrize("content", ["{not json", "[]", '{"factors": 3}'])
def test_a_corrupt_factor_file_is_reported_and_left_alone(tmp_path, content):
    path = tmp_path / "f.json"
    path.write_text(content, encoding="utf-8")
    store = FactorStore(str(path))
    assert store.error
    assert store.get("GB 111", "PC-1", "box") is None
    assert path.read_text(encoding="utf-8") == content


def test_one_bad_entry_does_not_cost_the_rest(tmp_path):
    path = tmp_path / "f.json"
    good = FactorStore(str(path))
    good.set("GB 111", "PC-1", "box", Decimal("12"), "szt")
    good.save()
    import json
    data = json.loads(path.read_text(encoding="utf-8"))
    data["factors"]["broken"] = {"factor": "abc", "base_unit": "kg"}
    path.write_text(json.dumps(data), encoding="utf-8")
    assert FactorStore(str(path)).get("GB 111", "PC-1", "box") == (Decimal("12"), "szt")


def test_default_paths_sit_beside_the_app_and_outside_configs(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "app_dir", lambda: str(tmp_path))
    assert paths.settings_path() == str(tmp_path / "settings.json")
    assert paths.unit_factors_path() == str(tmp_path / "unit_factors.json")

    save_settings(Settings(["kg"]))
    store = FactorStore()
    store.set("GB 111", "PC-1", "box", Decimal("12"), "szt")
    store.save()
    assert (tmp_path / "settings.json").is_file()
    assert (tmp_path / "unit_factors.json").is_file()
    # Every *.json in a config directory is listed as a mapping profile.
    names = mapping.available_configs()
    assert "settings" not in names and "unit_factors" not in names


def test_state_files_get_ordinary_permissions(tmp_path):
    import os
    old = os.umask(0o022)
    try:
        save_settings(Settings(["kg"]), str(tmp_path / "settings.json"))
    finally:
        os.umask(old)
    if os.name == "posix":
        assert os.stat(tmp_path / "settings.json").st_mode & 0o777 == 0o644
    assert os.listdir(tmp_path) == ["settings.json"]
