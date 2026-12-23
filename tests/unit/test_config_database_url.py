# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from sqlalchemy.engine import make_url

from pados.config import Settings


def test_a_password_with_url_characters_stays_the_password() -> None:
    settings = Settings(_env_file=None).model_copy(update={"db_user": "us:er", "db_password": "a/b@c:d%20 e"})
    url = make_url(settings.database_url)
    assert (url.username, url.password, url.host) == ("us:er", "a/b@c:d%20 e", settings.db_host)
