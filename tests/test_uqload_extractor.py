import pytest

from mediaflow_proxy.extractors.base import ExtractorError
from mediaflow_proxy.extractors.uqload import UqloadExtractor

HLS = "https://strm14.uqload.vc/hls2/02/06364/azhg251ufo9g_h/master.m3u8?t=tok&s=1&e=2"
MP4 = "https://cdn.example.com/media/example.mp4"

# Minimal Dean Edwards p.a.c.k.e.r. payload: "sources:[{file:"HLS"}]"
PACKED_HLS = (
    "eval(function(p,a,c,k,e,d){while(c--)if(k[c])p=p.replace(new RegExp('\\\\b'+c.toString(a)+'\\\\b','g'),k[c]);return p}"
    "('0:[{1:\"2\"}]',36,3,'sources|file|" + HLS + "'.split('|')))"
)


@pytest.fixture
def fake_session(monkeypatch):
    """Replace curl_cffi's AsyncSession with a stub returning a fixed page."""

    def install(text, url="https://uqload.vc/embed-azhg251ufo9g.html", status_code=200):
        class FakeResponse:
            def __init__(self):
                self.status_code = status_code
                self.text = text
                self.url = url

        class FakeSession:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def get(self, *_args, **_kwargs):
                return FakeResponse()

        monkeypatch.setattr("mediaflow_proxy.extractors.uqload.AsyncSession", FakeSession)

    return install


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('window.sources:["' + MP4 + '"],x:1', MP4),
        ('jwplayer("v").setup({sources:[{file:"' + HLS + '"}],image:"x"})', HLS),
        ("<html>no player here</html>", None),
        (PACKED_HLS, None),  # packed payload is only found after unpacking
    ],
)
def test_uqload_find_video(text, expected):
    assert UqloadExtractor._find_video(text) == expected


async def test_uqload_unpacks_packed_player_and_uses_hls_endpoint(fake_session):
    fake_session(f"<script>{PACKED_HLS}</script>")
    result = await UqloadExtractor({}).extract("https://uqload.vc/embed-azhg251ufo9g.html")

    assert result["destination_url"] == HLS
    assert result["mediaflow_endpoint"] == "hls_manifest_proxy"
    assert result["request_headers"]["referer"] == "https://uqload.vc/"


async def test_uqload_plain_mp4_uses_stream_endpoint(fake_session):
    fake_session(f'<script>sources:["{MP4}"]</script>')
    result = await UqloadExtractor({}).extract("https://uqload.vc/embed-demo.html")

    assert result["destination_url"] == MP4
    assert result["mediaflow_endpoint"] == "proxy_stream_endpoint"


async def test_uqload_reports_missing_source(fake_session):
    fake_session("<html>nothing</html>")
    with pytest.raises(ExtractorError, match="video URL not found"):
        await UqloadExtractor({}).extract("https://uqload.vc/embed-demo.html")
