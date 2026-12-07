"""Avis Google via l'API Places (réseau simulé)."""
import json

import pytest

from recode import reviews

CONTENT = {"business": {"name": "Au Tracteur"},
           "contact": {"address": {"street": "17, Rue de Chevelipont", "postal_code": "1490", "city": "Court-St-Etienne"}}}


class Resp:
    def __init__(self, data, code=200):
        self.status_code, self._d, self.text = code, data, json.dumps(data)

    def json(self):
        return self._d


def test_fetch_reviews(tmp_path, monkeypatch):
    calls = {}

    def post(url, **kw):
        calls["query"] = kw["json"]["textQuery"]
        return Resp({"places": [
            {"id": "autre", "formattedAddress": "Rue X, 5000 Namur"},          # homonyme : ignoré
            {"id": "bon", "formattedAddress": "Rue de Chevelipont 17, 1490 Court-Saint-Étienne"}]})

    def get(url, **kw):
        assert url.endswith("/places/bon")
        return Resp({"rating": 4.6, "userRatingCount": 312, "googleMapsUri": "https://maps.google.com/?cid=1",
                     "reviews": [
                         {"rating": 5, "originalText": {"text": "Super burger !"}, "text": {"text": "Super burger!"},
                          "authorAttribution": {"displayName": "Julie D.", "uri": "https://g/julie"},
                          "relativePublishTimeDescription": "il y a 2 mois"},
                         {"rating": 2, "originalText": {"text": "Trop d'attente"}},           # < 4 étoiles
                         {"rating": 5, "authorAttribution": {"displayName": "Sans texte"}}]})  # pas de texte

    monkeypatch.setattr(reviews.requests, "post", post)
    monkeypatch.setattr(reviews.requests, "get", get)
    data = reviews.fetch_reviews(CONTENT, tmp_path, key="k")
    assert "Au Tracteur" in calls["query"] and "1490" in calls["query"]
    assert data["rating"] == 4.6 and data["count"] == 312
    assert data["reviews"] == [{"author": "Julie D.", "author_url": "https://g/julie", "rating": 5,
                                "text": "Super burger !", "date": "il y a 2 mois", "publish_time": ""}]
    assert json.loads((tmp_path / "reviews.json").read_text())["maps_url"].startswith("https://maps")


def test_no_safe_match(tmp_path, monkeypatch):
    monkeypatch.setattr(reviews.requests, "post",
                        lambda url, **kw: Resp({"places": [{"id": "x", "formattedAddress": "5000 Namur"}]}))
    with pytest.raises(reviews.ReviewsError, match="aucune fiche"):
        reviews.fetch_reviews(CONTENT, tmp_path, key="k")


def test_missing_key(tmp_path, monkeypatch):
    monkeypatch.delenv("GOOGLE_PLACES_API_KEY", raising=False)
    with pytest.raises(reviews.ReviewsError, match="GOOGLE_PLACES_API_KEY"):
        reviews.fetch_reviews(CONTENT, tmp_path)
