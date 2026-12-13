"""
Regressions-Tests zur Log-Durchsicht vom 13.12.2026:

  1. Der für ein frisches Thema reservierte Platz der Tagesvorschlags-Auswahl
     landete fast immer im selben Thema: Deckten die Vorlieben alle Themen bis
     auf eines ab, war das der einzige Kandidat – auch an Tagen, an denen es
     gerade erst dran war. Jetzt bleibt der Platz dann frei.
  2. Der Hinweis an die Dom-Seite war drei Tage fast derselbe und hängte jedes
     Mal eine „passt“-Begründung an, die das Netz aus D27 nicht kannte. Jetzt
     kennt er die Anfänge seiner letzten Hinweise, ein Netz prüft Wortfolgen
     von dort, und das Begründungs-Netz kennt die neuen Formen.
  3. Die Nachbesserung der Reaktion an die Sub-Seite nannte eine wiederholte
     Wortfolge „Wendungen von zuletzt“ – das Modell blieb dabei. Jetzt heißt
     sie „Wortfolge aus deinen letzten Reaktionen an ihn“.

Alle Beispiele sind erfunden (Muster, keine Live-Inhalte).

    python3 tests/test_review_d28.py
"""
import asyncio
import logging
import os
import random
import sys
import tempfile
from unittest.mock import AsyncMock, call, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import stubs  # noqa: E402

stubs.aktivieren()

from bot import config  # noqa: E402

config.DOMINA_CHAT_ID = "111"
config.SKLAVE_CHAT_ID = "222"
config.STATE_FILE = os.path.join(tempfile.mkdtemp(), "state.json")

from bot.handlers import stimmung  # noqa: E402
from bot.prompts import followup as fp  # noqa: E402
from bot.services import grok, modi  # noqa: E402
from bot.services import kategorie_logik as kl  # noqa: E402
from bot.services import persona_config as pc  # noqa: E402
from bot.services.db import progress as db_progress  # noqa: E402
from bot.services.db import vorschlaege as db_vorschlaege  # noqa: E402


class _Logs(logging.Handler):
    def __init__(self, logger):
        super().__init__(logging.DEBUG)
        self.logger, self.saetze = logger, []

    def emit(self, record):
        self.saetze.append((record.levelno, record.getMessage()))

    def info(self):
        return [m for lvl, m in self.saetze if lvl == logging.INFO]

    def __enter__(self):
        self._stufe = self.logger.level
        self.logger.setLevel(logging.DEBUG)
        self.logger.addHandler(self)
        return self

    def __exit__(self, *_):
        self.logger.removeHandler(self)
        self.logger.setLevel(self._stufe)


# --------------------------------------------------------------------------
# 1 – Frisches Thema: kein reservierter Platz für ein Thema, das gerade dran war
# --------------------------------------------------------------------------

# Je eine Vorliebe aus jedem Thema außer Schlagen, dazu die eine Kategorie ohne
# Thema – übrig bleibt als fremdes Thema nur Schlagen.
_FAST_ALLES = {"wunsch_kategorien": ["Anal", "Schlucken", "Piss_Play", "Facesitting", "Orgasmusverweigerung",
                                     "Sissy_Training", "Psycho", "Dienst", "Klassische_Fesselspiele"]}
_SCHLAGEN = set(kl._CLUSTER[2])


def test_frisches_thema_nicht_wiederholt():
    assert {"Spanking", "Paddle_Training"} <= _SCHLAGEN
    random.seed(7)
    # Nichts davon zuletzt dran: der Platz geht an das fremde Thema, wie bisher
    for _ in range(100):
        _, cross = kl.gewichtete_auswahl(_FAST_ALLES, letzte_kategorien=[], count=3, mit_cross_info=True)
        assert cross in _SCHLAGEN, cross
    # Kam es gerade dran – auch mit einer anderen Kategorie desselben Themas –,
    # bleibt der Platz frei, und das Thema kommt deutlich seltener
    for letzte in (["Paddle_Training"], ["Spanking", "Anal"]):
        mit = 0
        for _ in range(400):
            kats, cross = kl.gewichtete_auswahl(_FAST_ALLES, letzte_kategorien=letzte, count=3,
                                                mit_cross_info=True)
            assert cross is None, (letzte, cross)
            mit += bool(set(kats) & _SCHLAGEN)
        assert mit < 160, (letzte, mit)


# --------------------------------------------------------------------------
# 2 – Hinweis an die Dom-Seite: Begründung, Gefühl, Wiederholung
# --------------------------------------------------------------------------

def test_hinweis_regeln():
    assert "(aus „gut“ wird nicht „entspannt“)" in fp.STIMMUNG_BEIM_GESAGTEN
    regel = fp.STIMMUNG_HINWEIS_INTENSITAET
    assert "jetzt passt oder zu seiner Laune passt – begründe ihn gar nicht, auch nicht mit „das passt“" in regel
    assert fp.stimmung_hinweis_zuletzt([]) == ""
    zuletzt = fp.stimmung_hinweis_zuletzt(["er ist", "gib ihm"])
    assert "Beginne keinen Satz und keinen Teilsatz mit einer dieser Wortfolgen aus deinen letzten " \
           "Hinweisen an sie: „er ist“, „gib ihm“." in zuletzt, zuletzt


def test_regel_echo_varianten():
    f = stimmung._ohne_regel_echo
    assert f("Gib ihm heute ruhig etwas mehr zu tun, das passt zu seiner Laune.") == \
        "Gib ihm heute ruhig etwas mehr zu tun."
    assert f("Lass ihn heute etwas mehr arbeiten, wenn du magst – passt gerade perfekt.") == \
        "Lass ihn heute etwas mehr arbeiten, wenn du magst."
    assert f("Fordere ihn ruhig etwas mehr, das passt jetzt.") == "Fordere ihn ruhig etwas mehr."
    assert f("Lass ihn etwas Schönes für dich machen – einfach weil die Stimmung passt.") == \
        "Lass ihn etwas Schönes für dich machen."
    assert f("Er hat heute gute Laune im Gepäck.\n\nDas passt jetzt.") == "Er hat heute gute Laune im Gepäck."
    # keine Begründung: Frage danach, Aussage über die Sache, mitten im Satz
    for text in ("Frag ihn, ob das passt.", "Ein Abend auf dem Sofa, das passt gut zu ihm.",
                 "Das passt perfekt zu einem Abend zu zweit, an dem er kocht."):
        assert f(text) == text, text
        assert not stimmung._REGEL_ECHO_RE.search(text), text


def test_hinweis_wie_zuletzt():
    f = stimmung._hinweis_wie_zuletzt
    alt = ["Er ist heute ruhig. Lass ihn einfach machen.",
           "Er klingt munter. Gib ihm ruhig etwas mehr Arbeit."]
    assert f("Er ist heute gut drauf. Gib ihm ruhig etwas mehr zu tun.", alt) == \
        ["er ist", "gib ihm", "ihm ruhig etwas", "ruhig etwas mehr"]
    assert f("Bei ihm läuft es heute. Such dir etwas aus, das ihn fordert.", alt) == []
    assert f("Er ist heute gut drauf.", []) == []
    # was aus Frage, Antwort oder Klartext stammt, zählt nicht
    alt_mit_antwort = ["Bei ihm ist alles im Lot. Lass ihn."]
    eigen = 'Seine Antwort: """Alles im Lot"""'
    assert f("Er sagt, alles im Lot.", alt_mit_antwort, eigen) == []
    assert f("Er sagt, alles im Lot.", alt_mit_antwort) == ["alles im lot"]


async def test_hinweis_wie_zuletzt_nachgebessert():
    daten = 'Die Frage an ihn: """Wie geht es dir?"""\nSeine Antwort: """Gut"""'
    alt = ["Er ist heute ruhig. Gib ihm ruhig etwas mehr Arbeit."]
    erster = "Er ist heute gut drauf.\n\nGib ihm ruhig etwas mehr zu tun."
    zweiter = "Bei ihm läuft es heute.\n\nSuch dir etwas aus, das ihn fordert."
    with patch.object(grok, "simple", AsyncMock(side_effect=[erster, zweiter])) as modell, \
            _Logs(stimmung.logger) as logs:
        ergebnis = await stimmung._hinweis_an_dom(daten, "System", "Gut", alt)
    assert ergebnis == zweiter
    assert "Stimmungs-Hinweis mit Mängeln (wie zuletzt) – noch einmal." in logs.info(), logs.info()
    nachbessern = modell.call_args_list[1].kwargs["system"]
    assert "Wortfolgen aus deinen letzten Hinweisen an sie: „er ist“, „gib ihm“, „ihm ruhig etwas“ – schreib " \
           "sie diesmal nirgends, auch nicht abgewandelt." in nachbessern, nachbessern
    # ohne frühere Hinweise kein Mangel
    with patch.object(grok, "simple", AsyncMock(return_value=erster)) as modell:
        assert await stimmung._hinweis_an_dom(daten, "System", "Gut") == erster
    assert modell.await_count == 1


async def test_hinweis_gemerkt_und_vorgegeben():
    hinweis = "Bei ihm läuft es heute.\n\nSuch dir etwas aus, das ihn fordert."
    systeme = []

    async def modell(prompt, **kw):
        system = prompt[0] if isinstance(prompt, tuple) else kw.get("system", "")
        systeme.append(system)
        return hinweis if "Sag der Domina locker Bescheid" in system else "Schön. Was war heute das Beste?"

    merken = AsyncMock()
    with patch.object(db_progress, "save_training", AsyncMock(return_value="p1")), \
            patch.object(db_progress, "update_training", merken), \
            patch.object(db_vorschlaege, "get_recent_stimmung_reaktionen", AsyncMock(return_value=[])), \
            patch.object(db_vorschlaege, "get_recent_stimmung_hinweise",
                         AsyncMock(return_value=["Er ist heute ruhig. Lass ihn einfach machen."])) as laden, \
            patch.object(stimmung.grok, "simple", modell), \
            patch.object(stimmung.telegram_helper, "send_domina", AsyncMock()), \
            patch.object(modi, "ist_vanilla", lambda: False), \
            patch.object(pc, "sklave_anrede", lambda: ""), \
            _Logs(stimmung.logger):
        await stimmung._antwort_verarbeiten(None, config.SKLAVE_CHAT_ID, "Gut", AsyncMock(),
                                            frage="Wie geht es dir?", klartext="Stimmung: eher gut")
    assert laden.await_args.kwargs == {"limit": stimmung._HINWEIS_MERKE, "user_id": "sklave"}
    system = next(s for s in systeme if "Sag der Domina locker Bescheid" in s)
    assert "Wortfolgen aus deinen letzten Hinweisen an sie: „er ist“, „lass ihn“. Sag es diesmal anders." \
        in system, system
    assert call("p1", {"hinweis": hinweis}) in merken.call_args_list, merken.call_args_list

    # Ging der Hinweis nicht raus, wird auch nichts gemerkt
    merken = AsyncMock()
    with patch.object(db_progress, "save_training", AsyncMock(return_value="p2")), \
            patch.object(db_progress, "update_training", merken), \
            patch.object(db_vorschlaege, "get_recent_stimmung_reaktionen", AsyncMock(return_value=[])), \
            patch.object(db_vorschlaege, "get_recent_stimmung_hinweise", AsyncMock(side_effect=RuntimeError("weg"))), \
            patch.object(stimmung.grok, "simple", modell), \
            patch.object(stimmung.telegram_helper, "send_domina", AsyncMock(side_effect=RuntimeError("x"))), \
            patch.object(modi, "ist_vanilla", lambda: False), \
            patch.object(pc, "sklave_anrede", lambda: ""), \
            _Logs(stimmung.logger):
        await stimmung._antwort_verarbeiten(None, config.SKLAVE_CHAT_ID, "Gut", AsyncMock(),
                                            frage="Wie geht es dir?", klartext="Stimmung: eher gut")
    assert not any(c.args[1].get("hinweis") for c in merken.call_args_list), merken.call_args_list


# --------------------------------------------------------------------------
# 3 – Reaktion an die Sub-Seite: wiederholte Wortfolge eindeutig benannt
# --------------------------------------------------------------------------

def test_reaktion_wortfolge_benannt():
    alt = ["Das klingt fast zu brav für einen Montag. Was steckt dahinter?"]
    m = stimmung._reaktion_maengel("Dein Abend klingt fast zu ordentlich. Was war los?", alt, "Ordentlich", "")
    assert m == ["enthält eine Wortfolge aus deinen letzten Reaktionen an ihn: „klingt fast zu“ – schreib sie "
                 "diesmal nirgends, auch nicht abgewandelt"], m
    assert "Wendungen von zuletzt" not in " ".join(m)


def main():
    for fn in (test_frisches_thema_nicht_wiederholt, test_hinweis_regeln, test_regel_echo_varianten,
               test_hinweis_wie_zuletzt, test_reaktion_wortfolge_benannt):
        fn()
        print(f"✅ {fn.__name__}")
    for coro in (test_hinweis_wie_zuletzt_nachgebessert, test_hinweis_gemerkt_und_vorgegeben):
        asyncio.run(coro())
        print(f"✅ {coro.__name__}")
    print("\nAlle Tests zur Log-Durchsicht vom 13.12.2026 grün.")


if __name__ == "__main__":
    main()
