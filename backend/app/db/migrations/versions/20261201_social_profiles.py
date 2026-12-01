"""Instagram finds profiles, Facebook reads public groups; Scout drops Pinterest/Twitch/GitHub

Revision ID: 4e1a7c9d2b36
Revises: 9c4e2a7b5d10
Create Date: 2026-12-01 18:00:00+00:00

Data only. Request searches on Instagram and Facebook found designers advertising themselves
(every lead from them was rejected), so Instagram now reads profiles found on local niche
hashtags and Facebook reads public local groups; both run more often within the same monthly
cap. Scout no longer searches Pinterest, Twitch or GitHub and checks a profile's own website
instead of skipping it. Each source keeps its run state and any hand-entered groups or pages.
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4e1a7c9d2b36"
down_revision: str | None = "9c4e2a7b5d10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NICHES = [
    "bakery", "cakes", "barber", "hairstylist", "makeupartist", "nailtech", "lashtech",
    "photographer", "personaltrainer", "fitnesscoach", "tattoo", "florist", "catering",
    "foodtruck", "boutique", "interiordesigner", "weddingplanner", "dj", "influencer",
    "contentcreator", "blogger", "coach", "yogateacher", "doggroomer", "cleaningservice",
    "handyman", "plumber", "electrician", "landscaping", "smallbusiness",
]  # fmt: skip
INSTAGRAM = {
    "actor": "apify/instagram-hashtag-scraper",
    "profile_actor": "apify/instagram-profile-scraper",
    "niches": NICHES,
    "posts_per_run": 10,
    "profiles_per_run": 8,
    "min_followers": 100,
    "request_hashtags": [],
    "max_items": 10,
    "max_charge_usd": 0.03,
}
FACEBOOK = {
    "search_actor": "apify/facebook-search-scraper",
    "groups_actor": "apify/facebook-groups-scraper",
    "pages_actor": "apify/facebook-posts-scraper",
    "discover_groups": True,
    "keyword_search": False,
    "max_items": 7,
    "max_charge_usd": 0.04,
}
DROPPED = ("pinterest", "twitch", "github")


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE sources SET schedule_minutes = 480, "
            "config = CAST(:cfg AS jsonb) || jsonb_build_object('_state', "
            "COALESCE(config -> '_state', '{}'::jsonb)) WHERE key = 'social_instagram'"
        ),
        {"cfg": json.dumps(INSTAGRAM)},
    )
    conn.execute(
        sa.text(
            "UPDATE sources SET schedule_minutes = 360, "
            "config = CAST(:cfg AS jsonb) || jsonb_build_object("
            "'_state', COALESCE(config -> '_state', '{}'::jsonb), "
            "'public_group_urls', COALESCE(config -> 'public_group_urls', '[]'::jsonb), "
            "'public_page_urls', COALESCE(config -> 'public_page_urls', '[]'::jsonb)) "
            "WHERE key = 'social_facebook'"
        ),
        {"cfg": json.dumps(FACEBOOK)},
    )
    dropped = ", ".join(f"'{p}'" for p in DROPPED)
    op.execute(
        "UPDATE sources SET config = jsonb_set(config - 'skip_with_website', '{platforms}', "
        "COALESCE((SELECT jsonb_agg(p) FROM jsonb_array_elements(config -> 'platforms') p "
        f"WHERE p #>> '{{}}' NOT IN ({dropped})), '[]'::jsonb)) "
        "WHERE key = 'scout_profiles' AND config ? 'platforms'"
    )


def downgrade() -> None:
    # The previous configs were tuned by hand; nothing to restore safely.
    pass
