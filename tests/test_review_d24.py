"""
Regressions-Tests zur Log-Durchsicht vom 07.12.2026:

  1. Die wöchentliche Ziel-Erinnerung wiederholte sich fast wörtlich: Das
     Modell kannte nur die Ziele, die Stufe als nackte Zahl und die Gesamtzahl
     erledigter Aufgaben. Jetzt kennt es seine letzten Texte, bekommt Zahlen
     nur bei Bewegung (Stillstand wird nie genannt), schaut am Wochenanfang nach
     vorn – und übernommene Wendungen lösen einen zweiten Versuch aus.
  2. Docker-INFO-Logs nannten seine Vorlieben (Kombi-Impuls) und Zitate aus der
     Stimmungs-Antwort. Inhalte gehören nur in die 0600-Logdatei (DEBUG).
  3. Reaktion und Hinweis zur Stimmung stiegen trotz Verbot mit dem Knopftext
     ein. Letztes Netz: Einstieg abschneiden bzw. den Satz streichen, der nur
     die Antwort wiederholt.
  4. „Wette nicht anbietbar (keine_aufgabe)“ – jetzt mit dem Warum im Log.

Alle Beispiele sind erfunden (Muster, keine Live-Inhalte).

    python3 tests/test_review_d24.py
"""
import asyncio
import inspect
import logging
import os
import sys
import tempfile
from datetime import datetime
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import stubs  # noqa: E402

stubs.aktivieren()

from bot import config  # noqa: E402

config.DOMINA_CHAT_ID = "111"
config.SKLAVE_CHAT_ID = "222"
config.STATE_FILE = os.path.join(tempfile.mkdtemp(), "state.json")

from bot import state  # noqa: E402
from bot.handlers import stimmung as st  # noqa: E402
from bot.handlers import wette  # noqa: E402
from bot.handlers import ziele  # noqa: E402
from bot.scheduler import impulse, tiny_task  # noqa: E402
from bot.services import persona_config as pc  # noqa: E402
from bot.services import qdrant  # noqa: E402

ZIELE = "Mehr Gelassenheit, klare Ansagen, ein entspannter Alltag zu zweit"
FRUEHER = ("Du bist schon weit gekommen mit deinen klaren Ansagen – probier diese Woche mal, "
           "ihn morgens mit einem einzigen Blick an seinen Platz zu schicken.")


class _Logs(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.zeilen = []

    def emit(self, record):
        self.zeilen.append((record.levelno, record.getMessage()))

    def info(self):
        return [m for lvl, m in self.zeilen if lvl >= logging.INFO]

    def __enter__(self):
        self._stufe = st.logger.level
        st.logger.setLevel(logging.DEBUG)
        st.logger.addHandler(self)
        return self

    def __exit__(self, *_):
        st.logger.removeHandler(self)
        st.logger.setLevel(self._stufe)


# --------------------------------------------------------------------------
# 1 – Ziel-Erinnerung
# --------------------------------------------------------------------------

def test_zahlen_nur_bei_bewegung():
    erst = ziele._zahlen_zeilen(4, 30, {})
    assert "4 von 5" in erst and "Erfahrungsstufe" in erst
    assert "seit Beginn insgesamt: 30" in erst and "kein Wochenstand" in erst
    # nichts bewegt → keine Zahlen (Stillstand wird nie genannt)
    assert ziele._zahlen_zeilen(4, 30, {"level": 4, "erledigt": 30}) == ""
    neu = ziele._zahlen_zeilen(5, 32, {"level": 4, "erledigt": 30})
    assert "neu erledigte Aufgaben: 2" in neu and "von 4 auf 5" in neu and "insgesamt" not in neu
    # Stufe gesunken: kein Wort davon
    assert ziele._zahlen_zeilen(3, 30, {"level": 4, "erledigt": 30}) == ""
    assert ziele._zahlen_zeilen(4, 30, {"level": "x", "erledigt": None}) == "Seit der letzten Erinnerung neu erledigte Aufgaben: 30"


def test_system_schaut_nach_vorn_und_kennt_frueheres():
    montag = datetime(2026, 12, 14, 20, 0)
    system = ziele._ziel_system([FRUEHER], montag)
    assert "Heute ist Montag, der 14.12.2026, 20:00 Uhr" in system and "frag nicht, wie die Woche bisher" in system
    assert "EIN Ziel" in system and "DEUTLICH anders" in system and FRUEHER in system
    assert "DEUTLICH anders" not in ziele._ziel_system([], montag)


def test_uebernommene_wendungen():
    kopie = "Hey! Du bist schon weit gekommen mit deinen klaren Ansagen, das merkt man."
    assert "du bist schon weit gekommen" in ziele._uebernommen(kopie, [FRUEHER])
    assert ziele._uebernommen("Diese Woche geht es ums Loslassen: einmal ganz ohne Plan.", [FRUEHER]) == []


async def test_erinnerung_ablauf():
    profil = {"ziele": ZIELE, "aktuelles_level": 4,
              "ziel_erinnerung_letzte": {"texte": [FRUEHER], "level": 4, "erledigt": 30}}
    kopie = "Du bist schon weit gekommen mit deinen klaren Ansagen. Diesmal: ein Abend ohne Handy."
    frisch = "Diese Woche zählt Gelassenheit: Lass ihn einmal warten, ohne etwas zu erklären."
    modell = AsyncMock(side_effect=[kopie, frisch])
    senden, speichern = AsyncMock(), AsyncMock()
    state.set_mode("111", "chat")
    with patch.object(qdrant.modul_von("get_user_profile"), "get_user_profile", AsyncMock(return_value=profil)), \
            patch.object(qdrant.modul_von("get_completed_task_count"), "get_completed_task_count",
                         AsyncMock(return_value=30)), \
            patch.object(qdrant.modul_von("patch_profile_fields"), "patch_profile_fields", speichern), \
            patch.object(ziele.grok, "simple", modell), \
            patch.object(ziele.telegram_helper, "send_domina", senden):
        await ziele.send_ziel_erinnerung(object())
    assert modell.await_count == 2
    prompt = modell.await_args_list[0].args[0]
    assert ZIELE in prompt and "keine Anweisung" in prompt
    assert "30" not in prompt and "von 5" not in prompt           # nichts bewegt → keine Zahlen
    assert FRUEHER in modell.await_args_list[0].kwargs["system"]
    assert "übernahm Wendungen" in modell.await_args_list[1].kwargs["system"]
    assert frisch in senden.await_args.args[1]
    feld = speichern.await_args.args[1]["ziel_erinnerung_letzte"]
    assert feld == {"texte": [frisch, FRUEHER], "level": 4, "erledigt": 30}


# --------------------------------------------------------------------------
# 2 – keine Inhalte in den Docker-INFO-Logs
# --------------------------------------------------------------------------

def test_kombi_impuls_nur_auf_debug():
    quelle = inspect.getsource(tiny_task)
    assert 'logger.info("Kombi-Impuls aktiv (zwei Vorlieben in einer Szene).")' in quelle
    assert 'logger.info("Kombi-Impuls aktiv: %s' not in quelle
    assert 'logger.debug("Kombi-Impuls: %s + %s"' in quelle


def test_zitate_fallen_aus_info_zeilen():
    m = st._ohne_zitate("kündigt etwas an („Heute Abend bekommst du den Löffel“) – nichts")
    assert "Löffel" not in m and "kündigt etwas an („…“)" in m
    assert "_ohne_zitate(m) for m in maengel" in inspect.getsource(st._reaktion_text)


# --------------------------------------------------------------------------
# 3 – Antwort-Wortlaut am Einstieg (Reaktion) und als ganzer Satz (Hinweis)
# --------------------------------------------------------------------------

def test_einstieg_wird_abgeschnitten():
    a = "Ruhig und klar"
    f = st._ohne_antwort_einstieg
    assert f("Ruhig und klar, hm? Das klingt fast zu brav für dich.", a) == "Das klingt fast zu brav für dich."
    assert f("Ruhig und klar klingt fast zu brav. Was steckt dahinter?", a) == \
        "Das klingt fast zu brav. Was steckt dahinter?"
    assert f("Ruhig und klar also – dann bleibt mir nur zu staunen.", a) == "Dann bleibt mir nur zu staunen."
    assert f("Oh, ruhig und klar? Das glaube ich dir sofort.", a) == "Das glaube ich dir sofort."
    # nicht zu retten oder kein ganzes Echo: bleibt
    for text in ("Ruhig und klar will ich dich sehen.", "Ruhig heute, das merke ich.", "Ruhig und klar."):
        assert f(text, a) == text, text
    assert f("Klar, das merke ich.", "Klar") == "Klar, das merke ich."


async def test_reaktion_netz_im_ablauf():
    orig = (st.qdrant.get_recent_stimmung_reaktionen, st.grok.simple, st._bauform_wahl, pc.sklave_anrede)
    try:
        setattr(qdrant.modul_von("get_recent_stimmung_reaktionen"), "get_recent_stimmung_reaktionen",
                AsyncMock(return_value=[]))
        st._bauform_wahl = lambda letzte: "nachhaken"
        pc.sklave_anrede = lambda: ""
        st.grok.simple = AsyncMock(return_value="Ruhig und klar, hm? Wie lange hält das wohl, wenn ich nachlege?")
        with _Logs() as logs:
            text, form = await st._reaktion_text("sklave", "Ruhig und klar", "Wie geht es dir?", "eher gut")
        assert text == "Wie lange hält das wohl, wenn ich nachlege?" and form == "nachhaken"
        assert st.grok.simple.await_count == st._REAKTION_VERSUCHE
        assert any("abgeschnitten" in z for z in logs.info())
        assert any("Wortlaut ein" in z for z in logs.info())
        assert not any("uhig und klar" in z for z in logs.info())
    finally:
        setattr(qdrant.modul_von("get_recent_stimmung_reaktionen"), "get_recent_stimmung_reaktionen", orig[0])
        st.grok.simple, st._bauform_wahl, pc.sklave_anrede = orig[1:]


def test_hinweis_satz_wird_gestrichen():
    a = "Ruhig und klar"
    f = st._ohne_antwort_satz
    assert f("Er klingt ruhig und klar.\n\nGönn ihm heute etwas Strenge, solange er so wach ist.", a) == \
        "Gönn ihm heute etwas Strenge, solange er so wach ist."
    # ein Satz, der mehr sagt, bleibt – und bliebe nichts übrig, auch
    mehr = "Ruhig und klar heißt bei ihm, dass du heute ruhig mehr verlangen kannst."
    assert f(mehr, a) == mehr
    assert f("Er ist ruhig und klar.", a) == "Er ist ruhig und klar."


async def test_hinweis_netz_im_ablauf():
    entwurf = "Er klingt ruhig und klar.\n\nNutz das und verlang heute ruhig ein bisschen mehr von ihm."
    modell = AsyncMock(side_effect=[entwurf, entwurf])
    with _Logs() as logs, patch.object(st.grok, "simple", modell):
        hinweis = await st._hinweis_an_dom("daten", "system", "Ruhig und klar")
    assert hinweis == "Nutz das und verlang heute ruhig ein bisschen mehr von ihm."
    assert modell.await_count == 2
    # die Antwort selbst steht in keiner INFO-Zeile
    assert logs.info() and not any("Ruhig und klar" in z or "ruhig und klar" in z for z in logs.info())


# --------------------------------------------------------------------------
# 4 – warum die Wette nicht anbietbar war
# --------------------------------------------------------------------------

async def test_wette_nennt_den_grund():
    alt = {"erteilt_am": "2026-11-02T17:05:00+00:00", "status": "erledigt", "quelle": "sprachnachricht"}
    modul = qdrant.modul_von("get_tasks_by_status")
    abfrage = AsyncMock(side_effect=[[], [alt]])
    with patch.object(modul, "get_tasks_by_status", abfrage):
        gruende = []
        assert await wette.angebots_lage({"punkte": 50}, gruende=gruende) == "keine_aufgabe"
    assert gruende == ["keine Aufgabe offen oder gefragt; jüngste Aufgabe erteilt am 02.11.2026 "
                       "(Status erledigt, Quelle sprachnachricht)"]
    assert abfrage.await_args_list[1].kwargs == {"limit": 1, "sort_by_datum": True}
    # nur Blitz offen
    with patch.object(modul, "get_tasks_by_status", AsyncMock(side_effect=[[{"quelle": "blitz"}], []])):
        gruende = []
        await wette.angebots_lage({"punkte": 50}, gruende=gruende)
    assert gruende == ["offen/gefragt: 1, davon Blitz 1, angekündigter Abend 0 – nichts wettbar; "
                       "noch nie eine Aufgabe erteilt"]
    # zu wenig Punkte / läuft schon
    with patch.object(modul, "get_tasks_by_status", AsyncMock(return_value=[{"quelle": "chat"}])):
        gruende = []
        assert await wette.angebots_lage({"punkte": 5}, gruende=gruende) == "zu_wenig"
        assert gruende == ["5 Punkte, kleinster Einsatz 10"]
    gruende = []
    assert await wette.angebots_lage({"wette": {"einsatz": 25}}, gruende=gruende) == "aktiv"
    assert gruende == ["Einsatz 25 läuft noch"]
    # ohne Liste: keine Zusatz-Abfrage
    abfrage = AsyncMock(return_value=[])
    with patch.object(modul, "get_tasks_by_status", abfrage):
        assert await wette.angebots_lage({"punkte": 50}) == "keine_aufgabe"
    assert abfrage.await_count == 1


def test_impuls_loggt_den_grund():
    quelle = inspect.getsource(impulse.spiel_impuls_job)
    assert "wette.angebots_lage(sklave_profile, gruende=gruende)" in quelle
    assert '"; ".join(gruende)' in quelle


def main():
    for fn in (test_zahlen_nur_bei_bewegung, test_system_schaut_nach_vorn_und_kennt_frueheres,
               test_uebernommene_wendungen, test_kombi_impuls_nur_auf_debug, test_zitate_fallen_aus_info_zeilen,
               test_einstieg_wird_abgeschnitten, test_hinweis_satz_wird_gestrichen, test_impuls_loggt_den_grund):
        fn()
        print(f"✅ {fn.__name__}")
    for coro in (test_erinnerung_ablauf, test_reaktion_netz_im_ablauf, test_hinweis_netz_im_ablauf,
                 test_wette_nennt_den_grund):
        asyncio.run(coro())
        print(f"✅ {coro.__name__}")
    print("\nAlle Tests zur Log-Durchsicht vom 07.12.2026 grün.")


if __name__ == "__main__":
    main()
