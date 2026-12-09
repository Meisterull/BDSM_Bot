"""
Regressions-Tests zur Log-Durchsicht vom 09.12.2026:

  1. Der Tagesvorschlag sollte bevorzugt aus „Bestrafung“ kommen, ein Vergehen
     gab es nicht – er baute trotzdem ein „Strafmaß“ und begründete es mit
     seiner Stimmung. Jetzt: kein erfundenes Vergehen, Strafe aus Lust, die
     Stimmung ist nie der Grund dafür.
  2. Die Sperre „Stimmung als Begründung“ erkannte nur „er ist/wirkt gerade …“
     im letzten Absatz. „Er ist heute …“, „Er trägt gerade …“, „Sein Körper …
     heute …“ und ein Satz im mittleren Absatz rutschten durch.
  3. Die Herrin stellte in ihrer Reaktion ihre eigene Frage noch einmal
     (gleicher Anfang, gleiches Entweder-oder).
  4. Eine nasse Szene stand ohne Ort da, weil „Dusche/Bad“ gesperrt war – bei den
     nassen Kategorien bleibt das Bad jetzt erlaubt.
  5. Die Logzeile zu den Mängeln des Stimmungs-Hinweises brach mitten im Wort ab.

Alle Beispiele sind erfunden (Muster, keine Live-Inhalte).

    python3 tests/test_review_d26.py
"""
import asyncio
import logging
import os
import sys
import tempfile
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import stubs  # noqa: E402

stubs.aktivieren()

from bot import config  # noqa: E402

config.DOMINA_CHAT_ID = "111"
config.SKLAVE_CHAT_ID = "222"
config.STATE_FILE = os.path.join(tempfile.mkdtemp(), "state.json")

from bot.handlers import stimmung  # noqa: E402
from bot.prompts import followup as fp  # noqa: E402
from bot.scheduler import schablonen  # noqa: E402
from bot.services import grok, kategorie_logik  # noqa: E402


class _Logs(logging.Handler):
    """Fängt alle Zeilen eines Loggers ab (die Wurzel steht in den Tests auf WARNING)."""

    def __init__(self, logger):
        super().__init__(logging.DEBUG)
        self.logger, self.zeilen = logger, []

    def emit(self, record):
        self.zeilen.append((record.levelno, record.getMessage()))

    def info(self):
        return [m for lvl, m in self.zeilen if lvl >= logging.INFO]

    def __enter__(self):
        self._stufe = self.logger.level
        self.logger.setLevel(logging.DEBUG)
        self.logger.addHandler(self)
        return self

    def __exit__(self, *_):
        self.logger.removeHandler(self)
        self.logger.setLevel(self._stufe)


# --------------------------------------------------------------------------
# 1 – Bestrafung ohne erfundenes Vergehen
# --------------------------------------------------------------------------

def _tiny(**extra):
    system, user = fp.tiny_task_vorschlag(
        erfahrungsstand="erfahren", level=3, interessen=[], sklave_vorlieben=[],
        sklave_hard_limits=[], stimmung="Eher still: spürbar", **extra)
    return system + "\n" + user


def test_strafe_ohne_vergehen():
    text = _tiny(gewaehlte_kategorien=["Bestrafung", "Spanking"], cross_kategorie="Bestrafung")
    assert "Du kennst kein Vergehen, für das er gerade bestraft werden müsste – erfinde keins" in text
    assert "Strafe aus Lust" in text and "Schreib nicht hin, dass es kein Vergehen gibt" in text
    assert "Seine Stimmung ist nie der Grund für eine Strafe – sie bestimmt nur, wie hart sie ausfällt" in text
    # ohne Bestrafung unter den Kategorien kein Hinweis
    assert "Strafe aus Lust" not in _tiny(gewaehlte_kategorien=["Spanking", "Dienst"])
    # die Kategorie-Prüfung zählt auch die Strafe aus Lust
    assert "weil es gefällt" in kategorie_logik.merkmal("Bestrafung")


# --------------------------------------------------------------------------
# 2 – Stimmung als Begründung: breitere Erkennung, jeder Absatz hinter dem ersten
# --------------------------------------------------------------------------

AUFGABE = "Leg ihm das Tuch um und zähl bis zehn."


def test_stimmungs_begruendung_erkannt():
    ja = ["Er ist heute nur halb wach, da reicht wenig.",
          "Sein Körper steckt das heute weg, und der Abend ist lang.",
          "Er ist heute munter und will mehr, also darf es länger gehen.",
          "Er trägt gerade eine stille Unruhe, deshalb klar und kurz.",
          "Seine Woche war voll, also kurz halten.",
          "Er fühlt sich heute schwer an, also leise."]
    nein = ["Er ist heute dran.",
            "Er ist heute Abend dein Kissen.",
            "Sein Körper gehört dir.",
            "Er legt sich heute auf den Rücken.",
            "Er hat zuletzt alles ohne Murren erledigt, da darf es mehr sein."]
    for satz in ja:
        assert schablonen._stimmungs_satz(f"{AUFGABE}\n\n{satz}") == satz, satz
    for satz in nein:
        assert not schablonen._stimmungs_satz(f"{AUFGABE}\n\n{satz}"), satz


def test_stimmungs_satz_im_mittleren_absatz():
    mitte = "Er trägt gerade eine stille Unruhe, deshalb klar und kurz."
    text = f"{AUFGABE}\n\n{mitte}\n\nDas Tuch nimmst du ab, wenn du fertig bist."
    assert schablonen._stimmungs_satz(text) == mitte
    assert schablonen.stimmung_setzt_aus([text])
    assert schablonen._stimmungs_satz_entfernen(text) == f"{AUFGABE}\n\nDas Tuch nimmst du ab, wenn du fertig bist."
    # Satz mit anderem Inhalt im selben Absatz: nur der Stimmungs-Satz fällt weg
    text = f"{AUFGABE}\n\n{mitte} Das bleibt.\n\nSchluss."
    assert schablonen._stimmungs_satz_entfernen(text) == f"{AUFGABE}\n\nDas bleibt.\n\nSchluss."
    # im ersten Absatz (der Aufgabe) zählt er nicht
    assert not schablonen._stimmungs_satz(f"{mitte}\n\n{AUFGABE}")


# --------------------------------------------------------------------------
# 3 – Die Reaktion stellt ihre Frage nicht noch einmal
# --------------------------------------------------------------------------

FRAGE = "Spürst du gerade eher Ruhe oder Unruhe in dir?"


def test_reaktion_sperrt_frage_anfang():
    system, _ = fp.reaktion_auf_stimmung("Eher Ruhe", FRAGE, bauform="frage")
    assert '"spürst du"' in system
    assert "hat deine Frage schon beantwortet: Stell sie nicht in anderen Worten noch einmal" in system
    assert "frag auch nicht, wie sehr oder wie stark" in system and "neckend, mit einem kleinen Stich" in system
    # ohne Frage (von sich aus gemeldet) gibt es diese Zeile nicht
    system, _ = fp.reaktion_auf_stimmung("Eher Ruhe", bauform="frage")
    assert "deine Frage schon beantwortet" not in system


def test_reaktion_mangel_bei_frage_anfang():
    maengel = stimmung._reaktion_maengel("Spürst du die Ruhe eher angenehm oder eher leer?", [], "Eher Ruhe", FRAGE)
    assert any("beginnt wie deine Frage mit „spürst du“" in m for m in maengel), maengel
    maengel = stimmung._reaktion_maengel("Was hält dich heute so ruhig, mein Lieber?", [], "Eher Ruhe", FRAGE)
    assert not any("deine Frage" in m for m in maengel), maengel


# --------------------------------------------------------------------------
# 4 – Dusche/Bad bleibt bei den nassen Kategorien erlaubt
# --------------------------------------------------------------------------

def test_bad_bei_nassen_kategorien():
    zuletzt = ["Nimm ihn mit unter die Dusche und lass dir Zeit."]
    for kat in ("Toiletten_Sklave", "Piss_Play", "Enema_Play"):
        assert "Dusche/Bad als Schauplatz" not in schablonen._verbrauchte_zutaten(zuletzt, [kat, "Bestrafung"]), kat
    assert "Dusche/Bad als Schauplatz" in schablonen._verbrauchte_zutaten(zuletzt, ["Spanking", "Bestrafung"])


# --------------------------------------------------------------------------
# 5 – Mängel des Stimmungs-Hinweises im Log als Etiketten
# --------------------------------------------------------------------------

async def test_hinweis_maengel_als_etiketten():
    antwort = "Ziemlich wach und neugierig"
    erster = f"Er ist {antwort.lower()}. Lass ihn heute ruhig ein bisschen warten."
    zweiter = "Er ist offen für mehr. Lass ihn heute ruhig ein bisschen warten."
    with patch.object(grok, "simple", AsyncMock(side_effect=[erster, zweiter])), \
            _Logs(stimmung.logger) as logs:
        ergebnis = await stimmung._hinweis_an_dom("Daten", "System", antwort)
    assert ergebnis == zweiter
    assert "Stimmungs-Hinweis mit Mängeln (Antwort im Wortlaut) – noch einmal." in logs.info(), logs.info()
    assert not any("neugierig" in z for z in logs.info())


def main():
    for fn in (test_strafe_ohne_vergehen, test_stimmungs_begruendung_erkannt,
               test_stimmungs_satz_im_mittleren_absatz, test_reaktion_sperrt_frage_anfang,
               test_reaktion_mangel_bei_frage_anfang, test_bad_bei_nassen_kategorien):
        fn()
        print(f"✅ {fn.__name__}")
    for coro in (test_hinweis_maengel_als_etiketten,):
        asyncio.run(coro())
        print(f"✅ {coro.__name__}")
    print("\nAlle Tests zur Log-Durchsicht vom 09.12.2026 grün.")


if __name__ == "__main__":
    main()
