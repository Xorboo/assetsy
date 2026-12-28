import pytest

from scrapers.unity_scraper import UnityScraper


def test_create_message():
    data = {
        "assets": [
            {
                "name": "Card Game Sounds",
                "url": "https://assetstore.unity.com/packages/audio/sound-fx/card-game-sounds-112743",
                "coupon": "EPICSOUNDSANDFX2026",
            }
        ]
    }

    message = UnityScraper().create_message(data)

    assert "`EPICSOUNDSANDFX2026`" in message
    assert "[Card Game Sounds]" in message


def test_create_message_without_coupon():
    data = {"assets": [{"name": "Some-Asset", "url": "https://example.com", "coupon": None}]}

    message = UnityScraper().create_message(data)

    assert "No coupon available" in message
    assert "Some\\-Asset" in message


def test_create_message_no_assets():
    message = UnityScraper().create_message({"assets": []})

    assert "No free items found" in message


class FakeElement:
    def __init__(self, text="", href=None, children=None, data_type=None):
        self.text = text
        self.href = href
        self.data_type = data_type
        self.children = children or {}

    def get_attribute(self, name):
        return {"href": self.href, "data-type": self.data_type}.get(name)

    def find_element(self, by, value):
        return self.children[value][0]

    def find_elements(self, by, value):
        return self.children.get(value, [])


def test_parse_section_with_asset():
    section = FakeElement(
        children={
            "h2": [FakeElement("Card Game Sounds")],
            "a": [FakeElement(href="https://assetstore.unity.com/packages/card-game-sounds")],
            "span.body": [FakeElement("Use coupon code EPICSOUNDS at checkout")],
        }
    )

    assert UnityScraper()._parse_section(section) == {
        "name": "Card Game Sounds",
        "url": "https://assetstore.unity.com/packages/card-game-sounds",
        "coupon": "EPICSOUNDS",
    }


def test_parse_section_skips_check_back_soon_banner():
    section = FakeElement(
        children={
            "h2": [FakeElement("Check back soon!")],
            "span.body": [FakeElement("Publisher of the Week will return on December 10, 2026!")],
        }
    )

    assert UnityScraper()._parse_section(section) is None


def test_parse_section_raises_on_unknown_section_without_link():
    section = FakeElement(children={"h2": [FakeElement("Card Game Sounds")]})

    with pytest.raises(ValueError, match="Card Game Sounds"):
        UnityScraper()._parse_section(section)


def page_with_sections(*data_types):
    """Sale page without a CalloutSlim section"""
    sections = [FakeElement(data_type=data_type) for data_type in data_types]
    return FakeElement(children={"main section[data-type]": sections})


def test_find_sale_sections_returns_gift_sections():
    section = FakeElement()
    page = FakeElement(children={'section[data-type="CalloutSlim"]': [section]})

    assert UnityScraper()._find_sale_sections(page, timeout=0) == [section]


def test_find_sale_sections_empty_when_page_has_header_only():
    assert UnityScraper()._find_sale_sections(page_with_sections("Hero"), timeout=0) == []


@pytest.mark.parametrize("data_types", [(), ("Hero", "CalloutWide")])
def test_find_sale_sections_raises_on_unexpected_page(data_types):
    with pytest.raises(RuntimeError, match="sections found"):
        UnityScraper()._find_sale_sections(page_with_sections(*data_types), timeout=0)
