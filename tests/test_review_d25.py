"""
Regressions-Tests zur Log-Durchsicht vom 08.12.2026:

  1. In der Wett-Ansage an den Sub hing der Punkte-Hinweis als Halbsatz an der
     Strafe und las sich wie ein Teil davon – jetzt ein eigener kurzer Satz vor
     der Schlussfrage.
  2. Der Tagesvorschlag machte aus einer Antwort über seinen Tag eine Aussage
     über seine Lust („nur halb bei der Sache“). Die Antwort sagt nur, wonach
     gefragt war.
  3. Eine Wett-Idee ließ ihn verlieren, wenn sie nichts erlaubte – der Ausgang
     muss an seinem eigenen Verhalten liegen.
  4. Docker-INFO-Logs nannten Gegenstände, Kategorien, Vorlieben, Grenzen und
     die Anrede. Inhalte gehören nur in die 0600-Logdatei (DEBUG).
  5. „in diesem Tick reserviert“ stand auch eine halbe Stunde nach dem Versand
     des anderen Impulses im Log – der Anker hat jetzt Vorrang vor dem Claim.

Alle Beispiele sind erfunden (Muster, keine Live-Inhalte).

    python3 tests/test_review_d25.py
"""
import ast
import asyncio
import logging
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import stubs  # noqa: E402

stubs.aktivieren()

from bot import config  # noqa: E402

config.DOMINA_CHAT_ID = "111"
config.SKLAVE_CHAT_ID = "222"
config.STATE_FILE = os.path.join(tempfile.mkdtemp(), "state.json")

from bot.prompts import followup as fp  # noqa: E402
from bot.scheduler import impulse  # noqa: E402
from bot.services import persona_config as pc  # noqa: E402
from bot.services import qdrant  # noqa: E402

_WURZEL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Logs(logging.Handler):
    """Fängt alle Zeilen eines Loggers ab (die Wurzel steht in den Tests auf WARNING)."""

    def __init__(self, logger):
        super().__init__(logging.DEBUG)
        self.logger, self.zeilen = logger, []

    def emit(self, record):
        self.zeilen.append((record.levelno, record.getMessage()))

    def info(self):
        return [m for lvl, m in self.zeilen if lvl >= logging.INFO]

    def debug(self):
        return [m for lvl, m in self.zeilen if lvl == logging.DEBUG]

    def __enter__(self):
        self._stufe = self.logger.level
        self.logger.setLevel(logging.DEBUG)
        self.logger.addHandler(self)
        return self

    def __exit__(self, *_):
        self.logger.removeHandler(self)
        self.logger.setLevel(self._stufe)


# --------------------------------------------------------------------------
# 1 – Punkte als eigener Satz
# --------------------------------------------------------------------------

def test_punkte_eigener_satz():
    system, _ = fp.wette_an_sklaven("Er wettet, dass er morgen pünktlich den Tee bringt.", einsatz=30)
    assert "30 Punkte obendrauf" in system and "Beigabe" in system
    assert "eigenen kurzen Satz direkt vor der Schlussfrage" in system
    assert "nicht an den Satz mit dem Gewinn oder der Strafe" in system
    assert "Halbsatz" not in system
    # ohne Einsatz kein Punkte-Satz
    system, _ = fp.wette_an_sklaven("Er wettet, dass er morgen pünktlich den Tee bringt.")
    assert "Punkte obendrauf" not in system


# --------------------------------------------------------------------------
# 2 – Die Stimmungs-Antwort sagt nur, wonach gefragt war
# --------------------------------------------------------------------------

def _tiny(**extra):
    system, user = fp.tiny_task_vorschlag(
        erfahrungsstand="erfahren", level=2, interessen=[], sklave_vorlieben=[],
        sklave_hard_limits=[], stimmung="Woche: halb so stressig wie befürchtet", **extra)
    return system + "\n" + user


def test_stimmung_nicht_umdeuten():
    text = _tiny()
    assert "Die Antwort sagt nur, wonach gefragt war" in text
    assert "geht es um seinen Tag, nicht um ihn" in text
    assert "Schließ daraus nicht auf seine Lust, Laune oder Aufmerksamkeit" in text
    # Soll die Stimmung gar nicht erwähnt werden, entfällt der Satz (nur Ton und Intensität)
    assert "Die Antwort sagt nur, wonach gefragt war" not in _tiny(stimmung_nicht_nennen=True)


# --------------------------------------------------------------------------
# 3 – Wett-Idee: Der Ausgang liegt an ihm
# --------------------------------------------------------------------------

def test_wette_ausgang_an_ihm():
    system, _ = fp.wett_idee(["Tee ans Bett"], [], ["Lesen"], [])
    assert "liegt allein an seinem eigenen Verhalten" in system
    assert "nur mit deiner Erlaubnis erfüllen kann, ist keine Wette" in system
    assert "Du darfst den Anstoß geben" in system


# --------------------------------------------------------------------------
# 4 – Keine Inhalte auf INFO/WARNING
# --------------------------------------------------------------------------

# Argument-Ausdrücke, die Inhalt tragen (Vorlieben, Grenzen, Kategorien,
# Gegenstände, Freitext). Auf INFO/WARNING/ERROR dürfen sie nicht stehen.
_INHALT_ARG = re.compile(
    r'^(v|diff|funde|alt|neu|basis|kategorie|kategorien|gewaehlte_kategorien|belegt|stimmung|'
    r'rueckfrage|szenario_name|verwaist_name|thema or .*)$'
    r'|join\((maengel|rest|funde|kategorien|neue|zu_viel|ohne_bezug)\b'
    r'|name\(wahl\)|szenario\["name"\]|\.get\("thema"|\.get\("kategorien"\)|task_text'
    r'|cache\["(sklave_anrede|persona_stil)"\]$')
# Schablonen-Funde sind feste Etiketten aus dem Code, kein Inhalt.
_ERLAUBT = ("Schablonen",)
_PLATZHALTER = re.compile(r"%(?:\([^)]*\))?[-#0 +]*\d*(?:\.\d+)?([a-zA-Z])")


def _inhalt_auf_info() -> list[str]:
    funde = []
    for wurzel, _, dateien in os.walk(os.path.join(_WURZEL, "bot")):
        if os.sep + "tools" in wurzel:
            continue
        for name in dateien:
            if not name.endswith(".py"):
                continue
            pfad = os.path.join(wurzel, name)
            with open(pfad, encoding="utf-8") as f:
                quelle = f.read()
            for knoten in ast.walk(ast.parse(quelle)):
                if not (isinstance(knoten, ast.Call) and isinstance(knoten.func, ast.Attribute)
                        and knoten.func.attr in ("info", "warning", "error", "exception")
                        and isinstance(knoten.func.value, ast.Name) and knoten.func.value.id == "logger"
                        and knoten.args and isinstance(knoten.args[0], ast.Constant)):
                    continue
                if any(e in str(knoten.args[0].value) for e in _ERLAUBT):
                    continue
                # Nur Text-Platzhalter zählen: „%d → %d“ mit alt/neu ist ein Punktestand.
                arten = _PLATZHALTER.findall(str(knoten.args[0].value).replace("%%", ""))
                for i, arg in enumerate(knoten.args[1:]):
                    teil = (ast.get_source_segment(quelle, arg) or "").strip()
                    if i < len(arten) and arten[i] not in ("s", "r"):
                        continue
                    if _INHALT_ARG.search(teil):
                        funde.append(f"{os.path.relpath(pfad, _WURZEL)}:{knoten.lineno} ← {teil}")
    return funde


def test_keine_inhalte_auf_info():
    funde = _inhalt_auf_info()
    assert not funde, "Inhalt auf INFO/WARNING:\n" + "\n".join(funde)


def test_waechter_schlaegt_an():
    """Der Wächter selbst: ein typischer Inhalts-Log würde gefunden."""
    for teil in ('"; ".join(maengel)', "name(wahl)[:40]", 'szenario["name"]', "kategorie",
                 'cache["sklave_anrede"]', "diff"):
        assert _INHALT_ARG.search(teil), teil
    for teil in ("len(maengel)", "kennung", "rolle", "point_id", '"gesetzt" if cache["sklave_anrede"] else "leer"'):
        assert not _INHALT_ARG.search(teil), teil


async def test_persona_ohne_anrede_auf_info():
    profil = {"bot_name": "Mira", "sklave_anrede": "Kleiner Igel", "persona_stil": "verspielt und streng"}
    with patch.object(qdrant.modul_von("get_user_profile"), "get_user_profile", AsyncMock(return_value=profil)), \
            _Logs(pc.logger) as logs:
        await pc.load()
    info = " ".join(logs.info())
    assert "Kleiner Igel" not in info and "verspielt" not in info, info
    assert "sklave_anrede=gesetzt" in info and "stil=gesetzt" in info
    assert pc.sklave_anrede() == "Kleiner Igel"


# --------------------------------------------------------------------------
# 5 – Sperrgrund: Anker vor Claim
# --------------------------------------------------------------------------

def test_anker_vor_claim():
    alt = impulse._impuls_claim
    try:
        jetzt = datetime.now(timezone.utc)
        frisch = (jetzt - timedelta(minutes=28)).isoformat()
        vor3h = (jetzt - timedelta(hours=3)).isoformat()
        # Claim vor 30 min, der andere Impuls ging vor 28 min raus → der Anker ist der Grund
        impulse._impuls_claim = jetzt - timedelta(minutes=30)
        assert impulse._impuls_sperrgrund(frisch) == "anker"
        # ohne frischen Anker bleibt es der Claim (der andere sendet gerade)
        assert impulse._impuls_sperrgrund(vor3h) == "claim"
        impulse._impuls_claim = None
        assert impulse._impuls_sperrgrund(vor3h) is None
    finally:
        impulse._impuls_claim = alt


def test_sperre_log_in_minuten():
    with _Logs(impulse.logger) as logs:
        impulse._log_sperre("Spiel-Impuls", "Coach-Impuls", "anker")
        impulse._log_sperre("Spiel-Impuls", "Coach-Impuls", "claim")
    minuten = int(impulse._IMPULS_KOLLISION.total_seconds() // 60)
    assert logs.info() == [
        f"Spiel-Impuls ausgesetzt – Kollisions-Sperre (Coach-Impuls ging vor weniger als {minuten} min raus).",
        "Spiel-Impuls ausgesetzt – Coach-Impuls hat den Slot in diesem Tick reserviert.",
    ], logs.info()


def main():
    for fn in (test_punkte_eigener_satz, test_stimmung_nicht_umdeuten, test_wette_ausgang_an_ihm,
               test_keine_inhalte_auf_info, test_waechter_schlaegt_an, test_anker_vor_claim,
               test_sperre_log_in_minuten):
        fn()
        print(f"✅ {fn.__name__}")
    for coro in (test_persona_ohne_anrede_auf_info,):
        asyncio.run(coro())
        print(f"✅ {coro.__name__}")
    print("\nAlle Tests zur Log-Durchsicht vom 08.12.2026 grün.")


if __name__ == "__main__":
    main()
