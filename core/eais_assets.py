"""
core/eais_assets.py
Asset types (EAIS IDD v5.4 Appendix 1) and operational status codes
(FID 38 SITREP) for USCG Encrypted AIS.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

ASSET_NOT_SPECIFIED = 0

# (code, description). Codes not listed are reserved.
ASSET_TYPES: List[Tuple[int, str]] = [
    (ASSET_NOT_SPECIFIED, "Not specified"),
    # USCG - cutters
    (1, "USCG 418' WMSL"), (2, "Maritime Security Cutter Medium WMSM"),
    (3, "USCG 154' WPC"), (4, "USCG 420' WAGB"), (5, "USCG 399' WAGB"),
    (6, "USCG 378' WHEC"), (7, "USCG 240' WLBB"), (8, "USCG 295' WIX"),
    (9, "USCG 282' WMEC"), (10, "USCG 270' WMEC"), (11, "USCG 225' WLB"),
    (12, "USCG 213' WMEC"), (13, "USCG 210' WMEC"), (14, "USCG 175' WLM"),
    (15, "USCG 179' WPC"), (16, "USCG 160' WLIC"), (17, "USCG 100' WLIC"),
    (18, "USCG 75' WLIC"), (19, "USCG 140' WTGB"), (20, "USCG 110' WPB"),
    (21, "USCG 100' WLI"), (22, "USCG 65' WLI"), (23, "USCG 75' WLR"),
    (24, "USCG 65' WLR"), (25, "USCG 65' WYTL"), (26, "USCG 87' WPB"),
    # USCG - boats
    (50, "Short Range Prosecutor (SRP)"), (51, "Long Range Interceptor (LRI)"),
    (52, "USCG ANB"), (53, "USCG ATB"), (54, "USCG ASB"), (55, "USCG BU"),
    (56, "USCG BUSL"), (57, "USCG CB-L"), (58, "USCG CB-M"), (59, "USCG CB-S"),
    (60, "USCG MLB"), (61, "USCG MSB"), (62, "USCG RB-HS"), (63, "USCG RB-S"),
    (64, "USCG TANB"), (65, "USCG UTB"), (66, "USCG UTL"), (67, "USCG UTM"),
    (68, "USCG CB-OTH"), (69, "USCG TPSB"),
    (70, "Special Purpose Craft - Law Enforcement"),
    (71, "Special Purpose Craft - Heavy Weather"),
    (72, "Special Purpose Craft - Shallow Water"),
    (73, "Special Purpose Craft - Nearshore Lifeboat"),
    (74, "Special Purpose Craft - Air"), (75, "USCG CB-ATON-L"),
    (76, "USCG RB-S II"), (77, "Special Purpose Craft - Boarding"),
    (78, "Special Purpose Craft - Training"), (79, "USCG RB-M"),
    (80, "USCG CB-ATON-M"), (81, "Special Purpose Craft - Screening"),
    # USCG - aircraft
    (100, "Vertical takeoff UAV"), (101, "High Altitude Endurance UAV"),
    (102, "USCG HC-130H"), (103, "USCG HC-130J"), (104, "USCG HU-25A"),
    (105, "USCG HU-25B"), (106, "USCG HU-25C"), (107, "USCG HC-144A"),
    (108, "USCG HH-60"), (109, "USCG MH-60"), (110, "USCG HH-65C"),
    (111, "USCG MH-65C"), (112, "USCG MH-68A"),
    # USCG - other
    (130, "Boarding Team"), (131, "Patrol from shore"), (132, "Mobile Team"),
    # Other government agencies
    (200, "Navy: Ship"), (201, "Navy: Boat"), (202, "Navy: Submarine"),
    (203, "Navy: Helicopter"), (204, "Navy: Fixed-Wing"), (205, "Navy: UAV"),
    (206, "Military Sealift Command: Ship"), (207, "Military Sealift Command: Boat"),
    (208, "DOD - Other: UAV"), (209, "DOD - Other: Fixed-Wing"),
    (210, "DOD - Other: Helicopter"), (211, "DOD - Other: Boat"),
    (212, "CBP: Boat"), (213, "CBP: Helicopter"), (214, "CBP: Fixed-Wing"),
    (215, "Federal Law Enforcement: Boat"), (216, "Federal Law Enforcement: Helicopter"),
    (217, "Federal Law Enforcement: Fixed-Wing"), (218, "Federal Agency - Other: Ship"),
    (219, "Federal Agency - Other: Boat"), (220, "Federal Agency - Other: Helicopter"),
    (221, "Federal Agency - Other: Fixed Wing"), (222, "Coast Guard Auxiliary Boat"),
    (223, "Coast Guard Auxiliary Fixed-Wing"), (224, "Air Force Auxiliary Fixed-Wing"),
    (225, "State Police: Boat"), (226, "State Police: Helicopter"),
    (227, "State Agency - Other: Boat"), (228, "State Agency - Other: Helicopter"),
    (229, "Local Police: Boat"), (230, "Local Police: Helicopter"),
    (231, "Local Fire/Rescue: Boat"), (232, "Local Agency - Other: Boat"),
    (233, "Local Agency - Other: Helicopter"),
]

ASSET_NAMES: Dict[int, str] = dict(ASSET_TYPES)

OP_STATUS_DEFAULT = 1
OP_STATUSES: List[Tuple[int, str]] = [
    (0, "Unknown"),
    (1, "Ops normal"),
    (2, "On scene as directed"),
    (3, "Returning to port/land"),
    (4, "Awaiting instructions"),
    (5, "Bravo at home port"),
    (6, "Bravo at port other than home"),
    (7, "Charlie, homeport"),
    (8, "Charlie, in repair"),
]

OP_STATUS_NAMES: Dict[int, str] = dict(OP_STATUSES)


def asset_label(code: int) -> str:
    return f"{code} - {ASSET_NAMES.get(code, 'Reserved')}"
