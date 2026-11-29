import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import solace


class Response:
    def __init__(self, values):
        self.content = json.dumps(values).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        for start in range(0, len(self.content), size):
            yield self.content[start:start + size]


class CatalogTests(unittest.TestCase):
    def catalog(self, offsets, values):
        get = Mock(return_value=Response(values))
        defaults = solace.FlagDefaults(get=get)
        store = SimpleNamespace(document=Mock(return_value={"flags": offsets}),
                                revision=0, cancel=threading.Event())
        return solace.OffsetCatalog(store=store, defaults=defaults), get

    def test_offsets_define_membership_and_values_are_joined_by_suffix(self):
        catalog, get = self.catalog({"First": 4096, "Second": 8192, "Third": 12288},
                                    {"DFIntFirst": 0, "FFlagSecond": False, "FFlagValueOnly": True})
        result = catalog.search()
        self.assertEqual([entry["name"] for entry in result["items"]], ["First", "Second", "Third"])
        self.assertEqual([entry["default_value"] for entry in result["items"]], ["0", "false", None])
        self.assertEqual([entry["rva"] for entry in result["items"]], ["0x1000", "0x2000", "0x3000"])
        self.assertEqual(result["count"], 3)
        self.assertEqual(catalog.find("First")["default_name"], "DFIntFirst")
        self.assertIsNone(catalog.find("FFlagValueOnly"))
        self.assertEqual(catalog.search("ValueOnly")["total"], 0)
        get.assert_called_once()
        self.assertEqual(get.call_args.args[0], solace.FLAG_VALUES_URL)

    def test_empty_string_and_raw_unprefixed_defaults_remain_present(self):
        catalog, _ = self.catalog({"Text": 4096, "Raw": 8192, "Rate": 12288},
                                 {"FStringText": "", "Raw": "false", "FFloatRate": 0.5})
        values = {item["name"]: item["default_value"] for item in catalog.search()["items"]}
        self.assertEqual(values, {"Text": "", "Raw": "false", "Rate": "0.5"})

    def test_ambiguous_types_do_not_guess_defaults(self):
        catalog, _ = self.catalog({"Both": 4096, "FIntBoth": 8192, "DFFlagBoth": 12288},
                                 {"FIntBoth": 12, "FFlagBoth": True})
        values = {item["name"]: item["default_value"] for item in catalog.search()["items"]}
        self.assertEqual(values, {"Both": None, "FIntBoth": "12", "DFFlagBoth": None})

    def test_network_failure_keeps_offsets_and_allows_forced_retry(self):
        catalog, get = self.catalog({"First": 4096}, {"FIntFirst": 10})
        get.side_effect = OSError("offline")
        result = catalog.search()
        self.assertEqual(result["items"][0]["default_value"], None)
        self.assertTrue(result["values_error"])
        catalog.search()
        self.assertEqual(get.call_count, 1)
        get.side_effect = None
        result = catalog.search(force=True)
        self.assertEqual(result["items"][0]["default_value"], "10")
        self.assertEqual(result["values_error"], "")

    def test_failed_refresh_retains_last_good_defaults(self):
        catalog, get = self.catalog({"First": 4096}, {"FIntFirst": 10})
        catalog.search()
        get.return_value = Response([])
        result = catalog.search(force=True)
        self.assertEqual(result["items"][0]["default_value"], "10")
        self.assertTrue(result["values_error"])

    def test_invalid_values_are_not_shown_as_defaults(self):
        catalog, _ = self.catalog({"First": 4096, "Second": 8192, "Third": 12288},
                                 {"FFlagFirst": None, "FFlagSecond": {}, "FFlagThird": True})
        self.assertEqual([item["default_value"] for item in catalog.search()["items"]], [None, None, "true"])

    def test_pagination_search_and_source_changes_use_offsets(self):
        catalog, _ = self.catalog({"First": 4096, "Second": 8192, "Third": 12288},
                                 {"FFlagSecond": True, "FFlagOnlyInValues": True})
        self.assertEqual(catalog.search(page=1, limit=1)["items"][0]["name"], "Second")
        self.assertEqual(catalog.search("third")["total"], 1)
        catalog.store.document.return_value = {"flags": {"NewOffset": 16384}}
        catalog.store.revision += 1
        result = catalog.search()
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["items"][0]["name"], "NewOffset")

    def test_offset_annotations_do_not_require_default_network(self):
        catalog, get = self.catalog({"First": 4096}, {"FFlagFirst": True})
        self.assertEqual(catalog.entries(), [{"name": "First", "rva": "0x1000"}])
        get.assert_not_called()

    def test_api_uses_source_default_instead_of_saved_or_preset_value(self):
        catalog, _ = self.catalog({"First": 4096, "Missing": 8192}, {"DFIntFirst": 0})
        with tempfile.TemporaryDirectory() as directory:
            app = solace.Api(directory, catalog=catalog)
            try:
                app.add_flag("DFIntFirst", "99")
                result = app.get_catalog("DFIntFirst")
                self.assertTrue(result["ok"])
                entry = result["items"][0]
                self.assertEqual(entry["full_name"], "DFIntFirst")
                self.assertEqual(entry["default_value"], "0")
                self.assertEqual(entry["value"], "0")
                self.assertTrue(app.add_catalog_flag("Missing")["ok"])
                added = next(row for row in app.rows if row["suffix"] == "Missing")
                self.assertTrue(added["needs_type"])
                self.assertFalse(added["enabled"])
                self.assertIsNone(app.get_catalog("Missing")["items"][0]["default_value"])
            finally:
                app.shutdown()

    def test_adding_catalog_flag_uses_the_source_type_and_value(self):
        catalog, _ = self.catalog({"First": 4096}, {"DFFlagFirst": False})
        with tempfile.TemporaryDirectory() as directory:
            app = solace.Api(directory, catalog=catalog)
            try:
                app.prefixes.mapping["First"] = "DFInt"
                self.assertTrue(app.add_catalog_flag("First")["ok"])
                self.assertEqual(app.rows[0]["name"], "DFFlagFirst")
                self.assertEqual(app.rows[0]["value"], "false")
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
