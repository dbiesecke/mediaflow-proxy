import base64
import json
import re
from typing import Dict, Any
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from mediaflow_proxy.extractors.base import BaseExtractor, ExtractorError
from mediaflow_proxy.extractors.public_player import player_urljoin


class VoeExtractor(BaseExtractor):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mediaflow_endpoint = "hls_manifest_proxy"

    async def extract(self, url: str, redirected: bool = False, **kwargs) -> Dict[str, Any]:
        response = await self._make_request(url)

        # See https://github.com/Gujal00/ResolveURL/blob/master/script.module.resolveurl/lib/resolveurl/plugins/voesx.py
        redirect_pattern = r"""window\.location\.href\s*=\s*(['"])([^'"]+)\1"""
        redirect_match = re.search(redirect_pattern, response.text, re.DOTALL)
        if redirect_match:
            if redirected:
                raise ExtractorError("VOE: too many redirects")

            return await self.extract(player_urljoin(response.url, redirect_match.group(2)), redirected=True)

        code_and_script_pattern = r'json">\["([^"]+)"]</script>\s*<script\s*src="([^"]+)'
        code_and_script_match = re.search(code_and_script_pattern, response.text, re.DOTALL)
        if code_and_script_match:
            payload, script_src = code_and_script_match.groups()
            script_url = player_urljoin(response.url, script_src)
        else:
            payload, script_url = self._player_scripts(response.text, response.url)
        if self.public_player is not None:
            script_response = await self._make_request(script_url, headers={"referer": response.url})
        else:
            script_response = await self._make_request(script_url)

        luts_pattern = r"(\[(?:'\W{2}'[,\]]){1,9})"
        luts_match = re.search(luts_pattern, script_response.text, re.DOTALL)
        if not luts_match:
            raise ExtractorError("VOE: unable to locate LUTs in external script")

        try:
            data = self.voe_decode(payload, luts_match.group(1))
        except ValueError as exc:
            raise ExtractorError("VOE: invalid player payload") from exc

        final_url = data.get("source") if isinstance(data, dict) else None
        if not isinstance(final_url, str) or not final_url:
            raise ExtractorError("VOE: failed to extract video URL")

        self.base_headers["referer"] = response.url
        return {
            "destination_url": final_url,
            "request_headers": self.base_headers,
            "mediaflow_endpoint": self.mediaflow_endpoint,
        }

    @staticmethod
    def _player_scripts(markup: str, page_url: str) -> tuple[str, str]:
        scripts = BeautifulSoup(markup, "lxml").find_all("script")
        origin = urlsplit(page_url).netloc
        for index, tag in enumerate(scripts):
            if tag.get("type") != "application/json" or tag.string is None:
                continue
            try:
                payload = json.loads(tag.string)
            except ValueError:
                continue
            if not isinstance(payload, list) or len(payload) != 1 or not isinstance(payload[0], str) or not payload[0]:
                continue
            for loader in scripts[index + 1 :]:
                if loader.get("type") == "application/json":
                    break
                src = loader.get("src")
                if not src or not re.fullmatch(r"loader\.[\w-]+\.js", urlsplit(src).path.rsplit("/", 1)[-1]):
                    continue
                target = player_urljoin(page_url, src)
                if urlsplit(target).netloc == origin:
                    return payload[0], target
        raise ExtractorError("VOE: unable to locate obfuscated payload or external script URL")

    @staticmethod
    def voe_decode(ct: str, luts: str) -> Dict[str, Any]:
        lut = ["".join([("\\" + x) if x in ".*+?^${}()|[]\\" else x for x in i]) for i in luts[2:-2].split("','")]
        txt = ""
        for i in ct:
            x = ord(i)
            if 64 < x < 91:
                x = (x - 52) % 26 + 65
            elif 96 < x < 123:
                x = (x - 84) % 26 + 97
            txt += chr(x)
        for i in lut:
            txt = re.sub(i, "", txt)
        ct = base64.b64decode(txt).decode("utf-8")
        txt = "".join([chr(ord(i) - 3) for i in ct])
        txt = base64.b64decode(txt[::-1]).decode("utf-8")
        return json.loads(txt)
