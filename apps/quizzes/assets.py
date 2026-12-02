import base64
import re

from .models import QuestionAsset


ASSET_SOURCE = re.compile(r'(?<=src=")/_quiz_asset/([0-9a-f]{64})(?=")')


def asset_urls(texts):
    digests = {digest for text in texts for digest in ASSET_SOURCE.findall(text)}
    return {
        asset.digest: f"data:{asset.mime_type};base64,{base64.b64encode(asset.data).decode('ascii')}"
        for asset in QuestionAsset.objects.filter(digest__in=digests)
    }


def insert_assets(text, assets):
    return ASSET_SOURCE.sub(lambda match: assets.get(match[1], match[0]), text)
