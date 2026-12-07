"""
Regressions-Tests zur Log-Durchsicht vom 06.12. bis 07.12.2026:

  1. Mit der Regel „Antworten sagen nur, wie viel“ (D22) kamen auf eine Frage
     nach Gefühlen bloße Mengen zur Wahl. Eine davon deuteten Reaktion und
     Hinweis an die Dom-Seite als Belastung, ein späterer Generator nicht.
     Jetzt hat jede Antwort eine Richtung (eher gut / eher schlecht / gemischt /
     gar nichts); bei Lust, Kraft, Energie ist die Menge selbst die Richtung.
     Darunter: Eine Antwort ohne Richtung wird nicht gedeutet.
  2. „Durchblutung“ traf die Grenze „Blut“ (über das Präfix „durch“) – der
     Entwurf wurde verworfen, mit ihm ein Sicherheitssatz.

Alle Beispiele sind erfunden (Muster, keine Live-Inhalte).

    python3 tests/test_review_d23.py
"""
import inspect
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import stubs  # noqa: E402

stubs.aktivieren()

from bot import config  # noqa: E402

config.DOMINA_CHAT_ID = "111"
config.SKLAVE_CHAT_ID = "222"
config.STATE_FILE = os.path.join(tempfile.mkdtemp(), "state.json")

from bot.handlers import stimmung as st  # noqa: E402
from bot.prompts import followup as fp  # noqa: E402
from bot.services import limits_check as lc  # noqa: E402


# --------------------------------------------------------------------------
# 1 – Antwort-Knöpfe mit Richtung, keine Deutung einer offenen Antwort
# --------------------------------------------------------------------------

def test_knoepfe_haben_eine_richtung():
    system, _ = fp.stimmung_antworten("Was bewegt dich gerade?")
    assert "JEDE sagt, wie es der Person damit geht" in system
    assert "„Etwas Schönes\", „Etwas Schweres\", „Beides gemischt\", „Gerade nichts\"" in system
    # bloße Menge ausdrücklich ausgeschlossen
    assert "Eine bloße Menge ohne Richtung" in system and "(„Alles\", „Vieles\", „Etwas\")" in system
    # Lust/Kraft: Menge ist die Richtung, ohne „gemischt“
    assert "ist die Menge selbst die Richtung" in system and "dort ohne „gemischt\"" in system
    # kein ausgedachtes Gefühl, kein Bewertungswort, übertragene Wörter übersetzen
    assert "„Etwas Warmes\"" in system
    assert "Keine Bewertungswörter wie „positiv\" oder „negativ\"" in system
    assert "„Was bewegt dich?\" fragt nach Gefühlen, nicht nach Bewegung" in system
    # die alte Fassung („nur wie viel“) ist weg
    assert "WIE VIEL davon da ist" not in system


def test_offene_antwort_wird_nicht_gedeutet():
    # Hinweis an die Dom-Seite: Regel für das Gesagte + eigener Fall bei der Intensität
    assert "dann deute sie in keine Richtung" in fp.STIMMUNG_BEIM_GESAGTEN
    assert "nicht als Überforderung" in fp.STIMMUNG_BEIM_GESAGTEN
    assert "rat zu keinem von beiden" in fp.STIMMUNG_HINWEIS_INTENSITAET
    assert "in beide Richtungen passt" in fp.STIMMUNG_HINWEIS_INTENSITAET
    quelle = inspect.getsource(st._antwort_verarbeiten)
    assert "STIMMUNG_BEIM_GESAGTEN" in quelle and "STIMMUNG_HINWEIS_INTENSITAET" in quelle
    # Herrin-Reaktion
    system, _ = fp.reaktion_auf_stimmung("Alles", "Was bewegt dich?", "Gefühle: alles")
    assert "leg ihm nichts in den Mund" in system and "keine Überforderung, keine Hochstimmung" in system


# --------------------------------------------------------------------------
# 2 – Durchblutung ist kein Blut
# --------------------------------------------------------------------------

def _trifft(text: str, limit: str = "Blut") -> bool:
    return bool(lc._prufe_liste(lc._normalisiere(text), [limit], "domina_grenze"))


def test_durchblutung_ist_kein_blut():
    for t in ("Bei den Klemmen bleibt seine Durchblutung deine Sache.",
              "Achte auf Durchblutungsstörungen an den Händen.",
              "DURCHBLUTUNG im Blick behalten."):
        assert not _trifft(t), t
        assert not _trifft(t, "Schneiden"), t           # „blut“ als Synonym einer anderen Grenze
    # alles andere mit Blut bleibt ein Treffer – auch „durchblutet“ (kann „getränkt“ heißen)
    for t in ("Es gibt kein Blut.", "Die Haut ist blutig.", "Eine Blutung ist tabu.", "Er blutet.",
              "Der Verband ist durchgeblutet.", "Der Verband ist durchblutet.", "Er verblutet fast vor Lust.",
              "Durchblutung egal, bis es blutet."):
        assert _trifft(t), t


def main():
    for fn in (test_knoepfe_haben_eine_richtung, test_offene_antwort_wird_nicht_gedeutet,
               test_durchblutung_ist_kein_blut):
        fn()
        print(f"✅ {fn.__name__}")
    print("\nAlle Tests zur Log-Durchsicht vom 06.12.–07.12.2026 grün.")


if __name__ == "__main__":
    main()
