"""PIR (Performance Index Rating) from a box-score row of the EuroLeague live API.

The fantasy game scores players by PIR (docs/game-rules.md). The live box score already carries it as
`Valuation`; rebuilding it from the counting stats checks that we read the fields right, and gives
the per-component breakdown the models use.
"""

from collections.abc import Mapping

# Field names as the live API's Boxscore returns them (docs/data-sources.md), including its spellings.
POSITIVE = ("Points", "TotalRebounds", "Assistances", "Steals", "BlocksFavour", "FoulsReceived")
NEGATIVE = ("Turnovers", "BlocksAgainst", "FoulsCommited")
SHOTS = (
    ("FieldGoalsAttempted2", "FieldGoalsMade2"),
    ("FieldGoalsAttempted3", "FieldGoalsMade3"),
    ("FreeThrowsAttempted", "FreeThrowsMade"),
)


def components(row: Mapping) -> dict[str, int]:
    """PIR split into its signed parts; their sum is the PIR."""
    parts = {k: int(row[k]) for k in POSITIVE}
    parts |= {k: -int(row[k]) for k in NEGATIVE}
    parts["MissedShots"] = -sum(int(row[att]) - int(row[made]) for att, made in SHOTS)
    return parts


def pir(row: Mapping) -> int:
    return sum(components(row).values())


def mismatches(boxscore: Mapping) -> list[tuple[str, int, int]]:
    """Players whose rebuilt PIR differs from the API's `Valuation`: (player, rebuilt, official)."""
    out = []
    for team in boxscore["Stats"]:
        for row in team["PlayersStats"]:
            rebuilt = pir(row)
            if rebuilt != row["Valuation"]:
                out.append((row["Player"], rebuilt, row["Valuation"]))
    return out
