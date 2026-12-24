"""Regions: each MG server, and which countries belong to it (2.0.1-beta11).

MG's own country lookup (the request the iSMART app makes before sign-in,
23 Dec 2026) showed four servers the integration didn't offer, so owners in
35 countries could only get in through Custom.
"""

import re
import sys
import unittest
from pathlib import Path

import test_setup_and_config_flow  # noqa: F401 - loads the stubbed mg_saic package

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "custom_components" / "mg_saic"

const = sys.modules["mg_saic.const"]

# region name -> (server, region code), as MG's lookup gives them
SERVERS = {
    "EU": ("gateway-mg-eu", "eu"),
    "Australia": ("gateway-mg-au", "au"),
    "Brazil": ("gateway-mg-br", "br"),
    "Israel": ("gateway-mg-il", "il"),
    "Turkey": ("gateway-mg-tr", "tr"),
    "Mexico": ("gateway-mg-use", "use"),
    "Middle East and North Africa": ("gateway-mg-gcc", "gcc"),
    "Southern and East Africa": ("gateway-mg-za", "za"),
    "Indonesia": ("gateway-mg-id", "id"),
    "Rest of World": ("gateway-mg-eu", "eu"),
}


class RegionTests(unittest.TestCase):
    def test_servers(self):
        for region, (host, code) in SERVERS.items():
            with self.subTest(region):
                self.assertEqual(
                    const.REGION_BASE_URIS[region],
                    f"https://{host}.soimt.com/api.app/v1/",
                )
                self.assertEqual(const.REGION_API_CODES[region], code)

    def test_every_region_has_a_code(self):
        self.assertEqual(set(const.REGION_BASE_URIS), set(const.REGION_API_CODES))

    def test_stored_names_are_never_renamed(self):
        # Config entries hold these; a renamed one would lose its server.
        for name in ("EU", "China", "Australia", "Brazil", "Israel", "Turkey",
                     "India", "Thailand", "Rest of World", "Custom"):
            self.assertIn(name, const.REGION_CHOICES)

    def test_the_form_shows_labels_but_stores_names(self):
        self.assertEqual(
            const.REGION_CHOICES["Brazil"], "Brazil, Latin America and the Caribbean"
        )
        self.assertEqual(const.REGION_CHOICES["Israel"], "Israel")
        self.assertLessEqual(set(const.REGION_LABELS), set(const.REGION_BASE_URIS))
        source = (PKG / "config_flow.py").read_text()
        self.assertEqual(source.count('vol.Required("region"): vol.In(REGION_CHOICES)'), 2)

    def test_the_docs_name_every_region_as_the_form_does(self):
        docs = (ROOT / "docs" / "regions.md").read_text()
        for region, label in const.REGION_CHOICES.items():
            with self.subTest(region):
                self.assertIn(f"**{label}", docs)

    def test_each_country_is_listed_once(self):
        docs = (ROOT / "docs" / "regions.md").read_text()
        countries = []
        for row in re.findall(r"^\| \*\*.+?\| (.+) \|$", docs, re.M):
            countries += [c.strip() for c in re.sub(r"\(.*\)", "", row).split(",")]
        self.assertEqual(len(countries), len(set(countries)))
        # 118 of the lookup's 120, plus Thailand (from its own app). Not China.
        self.assertEqual(len(countries), 119)

    def test_the_server_details_match_the_code(self):
        docs = (ROOT / "docs" / "regions.md").read_text()
        rows = re.findall(r"^\| .+? \| `(gateway-[a-z-]+)\.soimt\.com` \| `([a-z]+)`", docs, re.M)
        listed = set(rows)
        for region, (host, code) in SERVERS.items():
            with self.subTest(region):
                self.assertIn((host, code), listed)
        self.assertEqual(listed - set(SERVERS.values()), {("gateway-mg-th", "th")})

    def test_phone_codes(self):
        codes = [c["code"] for c in const.COUNTRY_CODES]
        self.assertEqual(len(codes), len(set(codes)))
        for code in ("+27", "+44", "+52", "+62", "+965", "+971", "+974"):
            self.assertIn(code, codes)


if __name__ == "__main__":
    unittest.main()
