import pytest

from app.podcasts import PodcastError, parse_duration, parse_feed

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">
  <channel>
    <title>Test Show</title>
    <itunes:author>Test Author</itunes:author>
    <description>A test podcast about testing.</description>
    <itunes:image href="https://example.com/show.jpg"/>
    <item>
      <title>Newer Episode</title>
      <pubDate>Wed, 10 Dec 2025 12:00:00 GMT</pubDate>
      <itunes:duration>1:02:03</itunes:duration>
      <description>Newer description</description>
      <enclosure url="https://example.com/newer.mp3" type="audio/mpeg" length="12345"/>
    </item>
    <item>
      <title>Older Episode</title>
      <pubDate>Tue, 09 Dec 2025 12:00:00 GMT</pubDate>
      <itunes:duration>2700</itunes:duration>
      <enclosure url="https://example.com/older.mp3" type="audio/mpeg" length="12345"/>
    </item>
    <item>
      <title>No audio</title>
      <pubDate>Mon, 08 Dec 2025 12:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""


def test_parse_duration_formats():
    assert parse_duration("1:02:03") == 3723
    assert parse_duration("45:00") == 2700
    assert parse_duration(3723) == 3723
    assert parse_duration("3723") == 3723
    assert parse_duration("") is None
    assert parse_duration("nope") is None
    assert parse_duration(None) is None


def test_parse_feed_orders_episodes_and_reads_enclosures():
    feed = parse_feed(RSS, "https://example.com/feed.xml")
    assert feed["title"] == "Test Show"
    assert feed["author"] == "Test Author"
    assert feed["image"] == "https://example.com/show.jpg"
    assert len(feed["episodes"]) == 2
    assert feed["episodes"][0]["title"] == "Newer Episode"
    assert feed["episodes"][0]["duration"] == 3723
    assert feed["episodes"][0]["url"] == "https://example.com/newer.mp3"
    assert feed["episodes"][1]["title"] == "Older Episode"
    assert feed["episodes"][1]["duration"] == 2700


def test_parse_feed_rejects_non_feed():
    with pytest.raises(PodcastError):
        parse_feed(b"this is not a feed", "https://example.com/feed.xml")
