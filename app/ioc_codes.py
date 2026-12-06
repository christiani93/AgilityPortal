"""IOC-Ländercodes (NOC, dreistellig) für das Nationalitäts-Dropdown der Person
(SW-Guide M-03 / M-10 Tierschutz-Teilnehmerliste, SWG-K-14).

WICHTIG: IOC-Codes weichen teils von ISO-3166-alpha-3 ab (Deutschland = IOC
**GER**, nicht DEU; Niederlande = **NED**; Schweiz = **SUI**). Die gespeicherte
`Person.nationality` ist der IOC-Code. Konsistent mit der AgilitySoftware-Liste
(`web_app/ioc_codes.py`) und dem Lizenz-Präfix-Mapping im AOA-Import.

`IOC_COUNTRIES` = geordnete (Code, Label)-Liste für das Dropdown: Schweiz zuerst
(häufigster Fall / Default), dann die Nachbar-/Europaländer, danach einige
weltweite. Für seltene Codes genügt die Validierung über `IOC_CODES`.
"""

# (IOC-Code, deutscher Anzeigename) – Reihenfolge = Dropdown-Reihenfolge.
IOC_COUNTRIES = [
    ("SUI", "Schweiz"),
    ("GER", "Deutschland"),
    ("FRA", "Frankreich"),
    ("ITA", "Italien"),
    ("AUT", "Österreich"),
    ("LIE", "Liechtenstein"),
    ("BEL", "Belgien"),
    ("NED", "Niederlande"),
    ("LUX", "Luxemburg"),
    ("ESP", "Spanien"),
    ("POR", "Portugal"),
    ("GBR", "Grossbritannien"),
    ("IRL", "Irland"),
    ("DEN", "Dänemark"),
    ("NOR", "Norwegen"),
    ("SWE", "Schweden"),
    ("FIN", "Finnland"),
    ("ISL", "Island"),
    ("POL", "Polen"),
    ("CZE", "Tschechien"),
    ("SVK", "Slowakei"),
    ("HUN", "Ungarn"),
    ("SLO", "Slowenien"),
    ("CRO", "Kroatien"),
    ("SRB", "Serbien"),
    ("BIH", "Bosnien und Herzegowina"),
    ("MNE", "Montenegro"),
    ("MKD", "Nordmazedonien"),
    ("ROU", "Rumänien"),
    ("BUL", "Bulgarien"),
    ("GRE", "Griechenland"),
    ("TUR", "Türkei"),
    ("EST", "Estland"),
    ("LAT", "Lettland"),
    ("LTU", "Litauen"),
    ("UKR", "Ukraine"),
    ("BLR", "Belarus"),
    ("RUS", "Russland"),
    ("MDA", "Moldau"),
    ("MON", "Monaco"),
    ("AND", "Andorra"),
    ("SMR", "San Marino"),
    ("MLT", "Malta"),
    ("CYP", "Zypern"),
    ("USA", "Vereinigte Staaten"),
    ("CAN", "Kanada"),
    ("BRA", "Brasilien"),
    ("JPN", "Japan"),
    ("CHN", "China"),
    ("KOR", "Südkorea"),
    ("AUS", "Australien"),
    ("NZL", "Neuseeland"),
    ("RSA", "Südafrika"),
]

# Gültigkeits-Set (nur Codes) – auch jene aus IOC_COUNTRIES enthalten.
IOC_CODES = frozenset(code for code, _label in IOC_COUNTRIES)


def is_valid_ioc_code(code: str) -> bool:
    return bool(code) and code.upper() in IOC_CODES
