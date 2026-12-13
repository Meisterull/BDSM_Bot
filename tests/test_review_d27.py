"""
Regressions-Tests zur Log-Durchsicht vom 10.12.2026:

  1. Der Stimmungs-Hinweis an die Dom-Seite las „nichts“ als Leere und als
     etwas, dem man nachgehen müsse, schrieb das Beispiel aus dem Prompt ab
     und hängte die Auswahl-Logik an („– das passt in beide Richtungen“).
  2. Der Klartext zur Antwort „nichts“ hieß „gar nichts“ – daraus las der
     Hinweis die Leere. Jetzt: „nichts Bestimmtes“, und das Netz fängt „gar
     nichts“ ab, wenn der Knopf das nicht sagt.
  3. An Kombi- und Ausstattungs-Tagen setzte der Text die vorab gewählten
     Kategorien oft nicht um – gespeichert wurde nichts. Jetzt werden auch die
     Kategorien des Impulses geprüft.
  4. Die Nachbesserung der Herrin-Reaktion hieß auch beim dritten Versuch
     „Dein erster Versuch“ und kannte nur den letzten Mangel.

Alle Beispiele sind erfunden (Muster, keine Live-Inhalte).

    python3 tests/test_review_d27.py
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
from bot.scheduler import tiny_task  # noqa: E402
from bot.services import grok, persona_config as pc  # noqa: E402
from bot.services.db import vorschlaege as db_vorschlaege  # noqa: E402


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
# 1 – Hinweis: „nichts“ ist keine Leere, keine Auswahl-Logik im Text
# --------------------------------------------------------------------------

def test_hinweis_regeln():
    assert "Heißt die Antwort „nichts“ (etwa „Gerade nichts“), ist gerade nichts Bestimmtes da" in \
        fp.STIMMUNG_BEIM_GESAGTEN
    assert "kein Zeichen für Leere, Rückzug oder ein Problem" in fp.STIMMUNG_BEIM_GESAGTEN
    regel = fp.STIMMUNG_HINWEIS_INTENSITAET
    assert "Schreib nicht hin, dass dein Vorschlag in beide Richtungen passt" in regel
    assert "weder schont noch fordert" in regel
    # das fertige Beispiel, das abgeschrieben wurde, ist weg
    assert "zu sich zu holen" not in regel


def test_regel_echo_gestrichen():
    f = stimmung._ohne_regel_echo
    # als angehängter Teilsatz
    assert f("Er klingt ruhig.\n\nHol ihn kurz zu dir und schau, wie er drauf ist – das passt in beide "
             "Richtungen.") == "Er klingt ruhig.\n\nHol ihn kurz zu dir und schau, wie er drauf ist."
    # als eigener Satz
    assert f("Er klingt ruhig. Das passt in beide Richtungen. Hol ihn kurz zu dir.") == \
        "Er klingt ruhig. Hol ihn kurz zu dir."
    # mitten im Satz
    assert f("Hol ihn zu dir, das passt in beide Richtungen, und sieh selbst nach.") == \
        "Hol ihn zu dir, und sieh selbst nach."
    # Ersatz-Begründung am Satzende – mitten im Satz mit Inhalt bleibt sie
    assert f("Er klingt ruhig. Lass ihn in Ruhe, ohne nachzuhaken – das passt jetzt am besten.") == \
        "Er klingt ruhig. Lass ihn in Ruhe, ohne nachzuhaken."
    assert f("Er klingt ruhig. Ein Abend auf dem Sofa, das passt gut zu ihm.") == \
        "Er klingt ruhig. Ein Abend auf dem Sofa, das passt gut zu ihm."
    # ohne Echo unverändert; bliebe nichts übrig, bleibt der Text
    assert f("Er klingt ruhig. Hol ihn kurz zu dir.") == "Er klingt ruhig. Hol ihn kurz zu dir."
    assert f("Passt in beide Richtungen.") == "Passt in beide Richtungen."


async def test_hinweis_regel_echo_nachgebessert():
    erster = "Er klingt ruhig.\n\nHol ihn kurz zu dir – das passt in beide Richtungen."
    zweiter = "Er klingt ruhig.\n\nHol ihn kurz zu dir und sieh selbst, wie er drauf ist."
    with patch.object(grok, "simple", AsyncMock(side_effect=[erster, zweiter])), \
            _Logs(stimmung.logger) as logs:
        ergebnis = await stimmung._hinweis_an_dom("Daten", "System", "Gerade nichts")
    assert ergebnis == zweiter
    assert "Stimmungs-Hinweis mit Mängeln (Auswahl-Logik) – noch einmal." in logs.info(), logs.info()
    # bleibt das Echo auch im zweiten Versuch: der Teilsatz fällt weg
    with patch.object(grok, "simple", AsyncMock(side_effect=[erster, erster])), \
            _Logs(stimmung.logger) as logs:
        ergebnis = await stimmung._hinweis_an_dom("Daten", "System", "Gerade nichts")
    assert ergebnis == "Er klingt ruhig.\n\nHol ihn kurz zu dir.", ergebnis
    assert "Stimmungs-Hinweis: Begründung mit der Auswahl-Logik gestrichen." in logs.info()


async def test_hinweis_leere_nachgebessert():
    daten = 'Die Frage an ihn: """Was geht dir gerade durch den Kopf?"""\nSeine Antwort: """Gerade nichts"""'
    erster = "Er wirkt heute innerlich leer.\n\nLass ihn heute einfach in Ruhe."
    zweiter = "Er hat gerade den Kopf frei.\n\nLass ihn heute einfach in Ruhe."
    with patch.object(grok, "simple", AsyncMock(side_effect=[erster, zweiter])) as modell, \
            _Logs(stimmung.logger) as logs:
        ergebnis = await stimmung._hinweis_an_dom(daten, "System", "Gerade nichts")
    assert ergebnis == zweiter
    assert "Stimmungs-Hinweis mit Mängeln (Leere) – noch einmal." in logs.info(), logs.info()
    assert "ohne „leer“" in modell.call_args_list[1].kwargs["system"]
    # Sprach die Frage selbst von Leere, ist das Wort gedeckt
    daten_leer = 'Die Frage an ihn: """Ist dein Kopf eher voll oder leer?"""\nSeine Antwort: """Eher leer"""'
    with patch.object(grok, "simple", AsyncMock(return_value="Er hat gerade einen leeren Kopf.\n\nLass ihn.")) \
            as modell:
        await stimmung._hinweis_an_dom(daten_leer, "System", "Eher leer")
    assert modell.await_count == 1
    assert "nenn die Person also nicht „leer“" in fp.STIMMUNG_BEIM_GESAGTEN
    # Der zweite Versuch wird mitgeprüft: Leere wiegt schwerer als der Wortlaut
    erster = "Er hat gerade nichts Bestimmtes im Kopf.\n\nLass ihn heute einfach in Ruhe."
    zweiter = "Bei ihm ist gerade alles leer.\n\nLass ihn heute einfach in Ruhe."
    with patch.object(grok, "simple", AsyncMock(side_effect=[erster, zweiter])), _Logs(stimmung.logger) as logs:
        ergebnis = await stimmung._hinweis_an_dom(daten, "System", "Gerade nichts")
    assert ergebnis == erster, ergebnis
    assert "Stimmungs-Hinweis mit Mängeln (Antwort im Wortlaut) – noch einmal." in logs.info(), logs.info()


# --------------------------------------------------------------------------
# 2 – Klartext zu „nichts“: nichts Bestimmtes, nicht „gar nichts“
# --------------------------------------------------------------------------

FRAGE_KOPF = "Was geht dir gerade durch den Kopf?"


def test_klartext_nichts():
    system, _ = fp.stimmung_antworten(FRAGE_KOPF)
    assert "oder dass gerade nichts Bestimmtes da ist" in system
    assert "Sagt eine Antwort, dass gerade nichts da ist, sagt der Klartext genau das: nichts Bestimmtes" in system
    assert "gerade gar nichts" not in system
    mehr = stimmung._sagt_mehr
    assert mehr("Nichts Großes", "Gedanken: gar nichts", FRAGE_KOPF) == ["gar"]
    assert mehr("Gerade nichts", "Gedanken: überhaupt nichts", FRAGE_KOPF) == ["überhaupt"]
    assert mehr("Gerade nichts", "Gedanken: gerade nichts Bestimmtes", FRAGE_KOPF) == []
    # sagt der Knopf es selbst, ist es gedeckt
    assert mehr("Gar nichts", "Gedanken: gar nichts", FRAGE_KOPF) == []
    # „gar nicht“ ohne „nichts/kein“ bleibt, wie es war
    assert mehr("Eher mau", "Stimmung: gar nicht gut", FRAGE_KOPF) == []
    assert mehr("Etwas Schönes", "Gedanken: eher Schönes", FRAGE_KOPF) == []


# --------------------------------------------------------------------------
# 3 – Impuls-Tage: auch die Kategorien des Impulses werden geprüft
# --------------------------------------------------------------------------

def test_impuls_kategorien():
    kombi = ["Einläufe: sie bekommt den Einlauf, er wartet daneben", "beim Kochen gefesselt sein"]
    kats = tiny_task._impuls_kategorien(kombi, None)
    assert "Enema_Play" in kats and "Klassische_Fesselspiele" in kats, kats
    # Kürzel aus Vorlieben-Zeilen zählen mit (Aliase)
    assert "Toiletten_Sklave" in tiny_task._impuls_kategorien(["KV"], None)
    # Ausstattung: der ganze Eintrag samt Klammer
    assert tiny_task._impuls_kategorien(None, "Kerzen (Wachsspiel)") == ["Schmerz"]
    assert tiny_task._impuls_kategorien(None, "Einlaufset (nur für sie)") == ["Enema_Play"]
    assert tiny_task._impuls_kategorien(None, None) == []


async def test_belegt_mit_impuls():
    gesehen = []

    async def pruefen(inhalt, kats):
        gesehen.append(list(kats))
        return [k for k in kats if k != "Spanking"]

    with patch.object(tiny_task.kategorie_logik, "kategorien_im_text_belegt", pruefen):
        belegt = await tiny_task._belegte_kategorien("Text", ["Spanking", "Anal"], ["Enema_Play", "Anal"])
    assert gesehen == [["Spanking", "Anal", "Enema_Play"]], gesehen
    assert belegt == ["Anal", "Enema_Play"]

    async def kaputt(inhalt, kats):
        raise RuntimeError("x")

    with patch.object(tiny_task.kategorie_logik, "kategorien_im_text_belegt", kaputt), \
            _Logs(tiny_task.logger):
        # bei Fehler bleibt es bei der Auswahl – ungeprüfte Impuls-Kategorien nicht
        assert await tiny_task._belegte_kategorien("Text", ["Spanking"], ["Enema_Play"]) == ["Spanking"]


# --------------------------------------------------------------------------
# 4 – Nachbesserung der Reaktion: alle bisherigen Mängel, richtig benannt
# --------------------------------------------------------------------------

ALT = [{"reaktion": "Na schön, dann eben ruhig. Ruhig steht dir gut.", "form": "lesen"},
       {"reaktion": "Ich merke, dass du heute leise bist. Leise gefällt mir.", "form": "frage"}]


def _nachbesser_zeile(system: str) -> str:
    return next((z for z in system.splitlines() if z.startswith("- So ging es bisher nicht")), "")


async def test_reaktion_maengel_gesammelt():
    aufrufe = []
    texte = ["Na schön, das hört man gern. Stille steht dir heute.",
             "Klingt nach einem Abend, an dem du heute leise bist. So gefällst du mir.",
             "Still bist du mir am liebsten. So gefällst du mir."]

    async def modell(prompt, **kw):
        aufrufe.append(prompt[0])
        return texte[len(aufrufe) - 1]

    with patch.object(db_vorschlaege, "get_recent_stimmung_reaktionen", AsyncMock(return_value=list(ALT))), \
            patch.object(stimmung, "_bauform_wahl", lambda letzte: "umdrehen"), \
            patch.object(pc, "sklave_anrede", lambda: ""), \
            patch.object(stimmung.grok, "simple", modell), \
            _Logs(stimmung.logger):
        text, form = await stimmung._reaktion_text("sklave", "Gerade nichts", FRAGE_KOPF, "")
    assert (text, form) == (texte[2], "umdrehen") and len(aufrufe) == 3, (text, len(aufrufe))
    assert not _nachbesser_zeile(aufrufe[0])
    zweite, dritte = _nachbesser_zeile(aufrufe[1]), _nachbesser_zeile(aufrufe[2])
    assert "beginnt wie zuletzt" in zweite and "Wortfolge" not in zweite, zweite
    assert "beginnt wie zuletzt" in dritte and "aus deinen letzten Reaktionen an ihn" in dritte, dritte
    assert "erster Versuch" not in aufrufe[2]


def main():
    for fn in (test_hinweis_regeln, test_regel_echo_gestrichen, test_klartext_nichts,
               test_impuls_kategorien):
        fn()
        print(f"✅ {fn.__name__}")
    for coro in (test_hinweis_regel_echo_nachgebessert, test_hinweis_leere_nachgebessert, test_belegt_mit_impuls,
                 test_reaktion_maengel_gesammelt):
        asyncio.run(coro())
        print(f"✅ {coro.__name__}")
    print("\nAlle Tests zur Log-Durchsicht vom 10.12.2026 grün.")


if __name__ == "__main__":
    main()
