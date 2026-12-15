"""PIR rebuilt from box-score rows. The first row is a real 2025-26 line (Larkin, game E2025_1)
reduced to the fields PIR uses; the second is synthetic, with every field distinct so a swapped or
dropped field changes the result."""

from euroleague_lab.pir import components, mismatches, pir

LARKIN = {
    "Player": "LARKIN, SHANE",
    "Points": 14,
    "FieldGoalsMade2": 5,
    "FieldGoalsAttempted2": 8,
    "FieldGoalsMade3": 0,
    "FieldGoalsAttempted3": 4,
    "FreeThrowsMade": 4,
    "FreeThrowsAttempted": 6,
    "TotalRebounds": 4,
    "Assistances": 5,
    "Steals": 0,
    "Turnovers": 2,
    "BlocksFavour": 0,
    "BlocksAgainst": 1,
    "FoulsCommited": 3,
    "FoulsReceived": 4,
    "Valuation": 12,
}

# Every field different, so each one's sign and presence shows in the total.
DISTINCT = {
    "Player": "SYNTHETIC",
    "Points": 30,
    "FieldGoalsMade2": 7,
    "FieldGoalsAttempted2": 13,
    "FieldGoalsMade3": 3,
    "FieldGoalsAttempted3": 11,
    "FreeThrowsMade": 7,
    "FreeThrowsAttempted": 9,
    "TotalRebounds": 17,
    "Assistances": 19,
    "Steals": 23,
    "Turnovers": 29,
    "BlocksFavour": 31,
    "BlocksAgainst": 37,
    "FoulsCommited": 41,
    "FoulsReceived": 43,
}
# 30+17+19+23+31+43 = 163; misses 6+8+2 = 16; 29+37+41 = 107  -> 163-16-107 = 40
DISTINCT["Valuation"] = 40


def test_real_line_matches_official_valuation():
    assert pir(LARKIN) == 12


def test_every_field_counts_with_its_sign():
    assert pir(DISTINCT) == 40
    parts = components(DISTINCT)
    assert parts["MissedShots"] == -16
    assert parts["FoulsReceived"] == 43 and parts["FoulsCommited"] == -41
    assert sum(parts.values()) == 40


def test_mismatches_reports_only_wrong_rows():
    wrong = dict(LARKIN, Player="WRONG", Valuation=13)
    box = {"Stats": [{"PlayersStats": [LARKIN, DISTINCT]}, {"PlayersStats": [wrong]}]}
    assert mismatches(box) == [("WRONG", 12, 13)]
