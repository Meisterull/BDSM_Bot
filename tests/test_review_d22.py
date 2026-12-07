"""
Regressions-Tests zur Log-Durchsicht vom 04.12. bis 06.12.2026:

  1. Unter einer Stimmungsfrage nach der Lust standen erfundene Tätigkeiten
     zur Wahl; der Hinweis an die Dom-Seite riet daraufhin zu etwas, das nie
     gemeint war. Die Knopf-Regel nennt jetzt das Gegenbeispiel.
  2. Eine Wett-Idee nannte eine Vorliebe in der erlaubten Richtung als Einsatz
     und wurde als Verstoß gegen eine einseitige Grenze („X des Subs“)
     verworfen. Coach-Texte werden jetzt in der Coach-Lesart geprüft („du“ ist
     dort die Dom-Seite), der Prompt verlangt das Besitzwort am Begriff.
  3. Die Herrin-Stimme stellte im Chat etwas für den Abend in Aussicht, wovon
     die Dom-Seite nichts erfuhr. Sie bekommt jetzt eine kurze Notiz – ohne
     das, was die Sub-Seite geschrieben hat.
  4. Eine Coach-Nachricht begann mit „<Name> hier.“ – der Namensfilter ließ
     „Hier.“ stehen.
  5. Vorschlag und Wett-Idee kannten die Uhrzeit nicht („Nachmittag“ am Abend,
     „morgen“ nach Mitternacht).

Alle Beispiele sind erfunden (Muster, keine Live-Inhalte).

    python3 tests/test_review_d22.py
"""
import asyncio
import inspect
import os
import sys
import tempfile
from datetime import datetime
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import stubs  # noqa: E402

stubs.aktivieren()

from bot import config  # noqa: E402

config.DOMINA_CHAT_ID = "111"
config.SKLAVE_CHAT_ID = "222"
config.STATE_FILE = os.path.join(tempfile.mkdtemp(), "state.json")

from bot.handlers import coach_quiz as cq  # noqa: E402
from bot.handlers import sklave as sk  # noqa: E402
from bot.prompts import followup as fp  # noqa: E402
from bot.prompts.followup import aufgaben_vorschlag as av, wette_vorschlag as wv  # noqa: E402
from bot.scheduler import schablonen, tiny_task  # noqa: E402
from bot.services import limits_check as lc, persona_config, zusage_notiz as zn  # noqa: E402

TZ = ZoneInfo(config.TIMEZONE)
GRENZE = "Speichel des Subs"       # erfundenes Beispiel einer einseitigen Grenze


class _Persona:
    def __init__(self, **felder):
        self.felder = felder

    def __enter__(self):
        self.alt = dict(persona_config._cache)
        persona_config._cache.update(self.felder)

    def __exit__(self, *exc):
        persona_config._cache.clear()
        persona_config._cache.update(self.alt)


# --------------------------------------------------------------------------
# 1 – Antwort-Knöpfe nennen keinen Inhalt
# --------------------------------------------------------------------------

def test_knopf_regel_ohne_inhalt():
    system, _ = fp.stimmung_antworten("Worauf hast du heute Lust?")
    assert "nennt KEINE Antwort einen Inhalt" in system
    assert "„Große Lust\"" in system                                     # die Lust-Skala (seit D23 mit Richtung)
    assert "Tätigkeiten" in system and "„Ein Buch lesen\"" in system      # das Gegenbeispiel


# --------------------------------------------------------------------------
# 2 – Einseitige Grenze in Coach-Texten
# --------------------------------------------------------------------------

def _trifft(text: str, limit: str = GRENZE, sprecher: str = "coach") -> bool:
    return bool(lc._prufe_liste(lc._normalisiere(text), [limit], "sklave_hard_limit", sprecher))


def test_coach_lesart_laesst_die_erlaubte_richtung_durch():
    for t in ("Verliert er, nimmst du seinen Mund für deine Spucke, und du allein sagst, wann Schluss ist.",
              "Dann gibst du ihm deine Spucke in den Mund.",
              "Er schluckt deine warme Spucke, bis du genug hast.",
              "Deine Spucke bekommt er direkt in seinen Mund.",
              "Zum Schluss landet deine Spucke auf seinem Gesicht.",
              "Er bekommt Spucke von dir, wenn er verliert."):
        assert not _trifft(t), t


def test_coach_lesart_bleibt_im_zweifel_treffer():
    for t in ("Verliert er, nimmst du seinen Mund für Spucke, und du allein sagst, wann Schluss ist.",  # kein Besitzwort
              "Verliert er, bekommt er Spucke.",
              "Er sammelt Spucke in deiner Hand.",                 # „dein“ gehört zur Hand
              "Du nimmst seine Spucke in deine Hand.",
              "Sein Speichel landet in deiner Hand.",
              "Er spuckt in deine Hand.",                          # Verbform
              "Du mischst seine und deine Spucke.",
              "Du nimmst deine Spucke und seine.",
              "Du nimmst deine Spucke und danach seine eigene.",
              "Deine Spucke und die aus seinem Mund.",
              "Die Spucke deines Sklaven bleibt draußen.",
              "Dein Sklave zeigt dir seine Spucke.",
              "Spucke von ihm ist tabu."):
        assert _trifft(t), t
    # ohne Richtung im Limit gibt es keine Ausnahme
    assert _trifft("Er schluckt deine Spucke.", limit="Speichel")
    # Gegenrichtung: tabu ist, was von der Dom-Seite stammt
    assert _trifft("Er schluckt deine Spucke.", limit="Speichel der Herrin")
    assert _trifft("Du sammelst seine Spucke in deinem Glas.", limit="Speichel der Herrin")
    assert not _trifft("Du bekommst seine Spucke in deinen Mund.", limit="Speichel der Herrin")
    # weibliche Sub-Seite: „ihr“ schreibt genauso zu wie „sein“
    assert _trifft("Du nimmst ihre Spucke in deine Hand.")
    assert not _trifft("Deine Spucke bekommt sie direkt in ihren Mund.")


def test_andere_lesarten_unveraendert():
    # Herrin spricht mit der Sub-Seite: „dein“ ist dort die Sub-Seite
    assert not _trifft("Du schluckst meine Spucke.", sprecher="herrin")
    assert _trifft("Du zeigst mir deine Spucke.", sprecher="herrin")
    assert _trifft("Er schluckt deine Spucke.", sprecher="herrin")
    # die Sub-Seite schreibt selbst
    assert not _trifft("Ich will deine Spucke schlucken.", sprecher="sub")
    assert _trifft("Ich zeige dir meine Spucke.", sprecher="sub")
    # unbekannte Lesart: keine Ausnahme
    assert _trifft("Er schluckt deine Spucke.", sprecher="irgendwer")


def test_wortschatz_luecken():
    # Kurzform am Satzende und die Verbform wurden gar nicht erkannt
    assert _trifft("Am Ende gibt es KV.", limit="Kaviar")
    assert _trifft("Am Ende gibt es KV, sonst nichts.", limit="Kaviar")
    assert _trifft("Er kackt auf den Boden.", limit="Kaviar")
    assert not _trifft("Am Ende gibt es Kuchen.", limit="Kaviar")


async def test_generator_reicht_die_lesart_durch():
    erlaubt = "Verliert er, schluckt er deine Spucke."
    from bot.services import grok
    with patch.object(grok, "simple", AsyncMock(return_value=erlaubt)) as mock:
        aus = await lc.generate_mit_limit_retry("P", [GRENZE], [], system="S", sprecher="coach")
        assert aus == erlaubt and mock.await_count == 1
        assert "sprecher" not in mock.await_args.kwargs          # geht nicht ans Modell
    # Standard bleibt die Herrin-Lesart: derselbe Satz wird dort verworfen und neu erzeugt
    with patch.object(grok, "simple", AsyncMock(side_effect=[erlaubt, "Er bringt dir Kaffee."])) as mock:
        aus = await lc.generate_mit_limit_retry("P", [GRENZE], [], system="S")
        assert aus == "Er bringt dir Kaffee." and mock.await_count == 2


def test_coach_lesart_verdrahtet():
    quelle = inspect.getsource(cq._wett_idee_generieren)
    assert 'sprecher="coach"' in quelle
    with open(tiny_task.__file__, encoding="utf-8") as f:
        tt = f.read()
    assert tt.count("limits_check.generate_mit_limit_retry(") == tt.count('sprecher="coach"') == 5


def test_prompt_verlangt_das_besitzwort():
    assert fp.einseitige_grenzen_hinweis(["Blut", "Nadeln"]) == ""
    hinweis = fp.einseitige_grenzen_hinweis(["Blut", GRENZE])
    assert GRENZE in hinweis and "Blut" not in hinweis
    assert "DIREKT" in hinweis and "„deinen …\"" in hinweis and "verworfen" in hinweis
    gegen = fp.einseitige_grenzen_hinweis(["Speichel der Herrin"])
    assert "Speichel der Herrin" in gegen and "„sein …\"" in gegen
    _, wette = fp.wett_idee(["Kaffee ans Bett"], ["Blut", GRENZE], ["Lesen"], [])
    assert "Einseitig gemeint: " + GRENZE in wette
    _, vorschlag = fp.tiny_task_vorschlag(erfahrungsstand="x", level=2, interessen=[], sklave_vorlieben=[],
                                          sklave_hard_limits=["Blut", GRENZE])
    assert "Einseitig gemeint: " + GRENZE in vorschlag
    _, ohne = fp.wett_idee(["Kaffee ans Bett"], ["Blut"], ["Lesen"], [])
    assert "Einseitig gemeint" not in ohne


# --------------------------------------------------------------------------
# 3 – Notiz an die Dom-Seite, wenn die Herrin-Stimme etwas ankündigt
# --------------------------------------------------------------------------

ANTWORT = ("Schön, Kleine Maus. Heute Abend trägst du die Schürze, bis ich sie dir abnehme, "
           "und deckst den Tisch für zwei.")
NOTIZ = "Für heute Abend: Er trägt die Schürze, bis du sie ihm abnimmst, und deckt den Tisch für zwei."


def test_vorfilter():
    assert zn.nennt_spaeter(ANTWORT)
    assert zn.nennt_spaeter("Morgen früh bringst du mir Kaffee ans Bett.")
    assert zn.nennt_spaeter("Später reden wir darüber.")
    assert not zn.nennt_spaeter("Zeig mir jetzt, wie du kniest, Kleine Maus.")
    assert not zn.nennt_spaeter("Erzähl mir, was du gerade trägst.")


def test_notiz_ohne_auftrag_und_in_der_laenge():
    assert zn._ohne_auftrag(NOTIZ) == NOTIZ
    assert zn._ohne_auftrag(NOTIZ + " Vergiss nicht, ihn daran zu erinnern.") == NOTIZ
    assert zn._ohne_auftrag("Du solltest ihn heute Abend fesseln.") == ""
    lang = " ".join(["Für heute Abend: Er deckt den Tisch für zwei und wartet an der Tür."] * 8)
    kurz = zn._zuschneiden(lang)
    assert len(kurz) <= zn.NOTIZ_MAX_ZEICHEN and kurz.endswith(".")
    assert zn._zuschneiden('„' + NOTIZ + '“') == NOTIZ


class _Lauf:
    """Ein Durchlauf von pruefe_und_melde mit gestelltem Modell und Versand."""

    def __init__(self, antworten, grenze=None):
        self.modell = AsyncMock(side_effect=list(antworten))
        self.senden = AsyncMock()
        self.grenze = AsyncMock(return_value=grenze or [])

    async def __call__(self, text=ANTWORT, offene=""):
        with patch.object(zn.grok, "simple", self.modell), \
                patch.object(zn.telegram_helper, "send_domina", self.senden), \
                patch.object(zn.limits_check, "verletzungen", self.grenze):
            return await zn.pruefe_und_melde(object(), text, offene)


async def test_notiz_ablauf():
    zn._GEMELDET.clear()
    # nichts zu melden: ein kurzer Aufruf, kein Versand
    lauf = _Lauf(["KEINE"])
    assert await lauf() is False and lauf.modell.await_count == 1 and not lauf.senden.await_count
    # ohne Zeitwort oder zu kurz: gar kein Aufruf
    lauf = _Lauf([])
    assert await lauf("Zeig mir jetzt, wie du kniest, und bleib so, bis ich dir wieder schreibe.") is False
    assert await lauf("Heute Abend.") is False and lauf.modell.await_count == 0
    # etwas zu melden: das schnelle Modell entscheidet, das gründliche schreibt
    lauf = _Lauf(["Für heute Abend: irgendwas", NOTIZ])
    assert await lauf(offene="- Tisch decken") is True
    assert lauf.modell.await_count == 2
    erster, zweiter = lauf.modell.await_args_list
    assert not erster.kwargs.get("reasoning") and zweiter.kwargs.get("reasoning") is True
    system = zweiter.kwargs["system"]
    assert "Das weiß sie schon" in system and "- Tisch decken" in system
    assert "Heute bereits gemeldet" not in system
    assert "wem er danach" in system                      # Blickrichtung umrechnen
    gesendet = lauf.senden.await_args.args[1]
    assert NOTIZ in gesendet and gesendet.startswith("📌") and "entscheidest du" in gesendet
    assert lauf.grenze.await_args.kwargs.get("sprecher") == "coach"
    # dieselbe Zusage noch einmal: steht jetzt als „bereits gemeldet“ im Prompt
    lauf = _Lauf(["KEINE"])
    assert await lauf() is False
    assert "Heute bereits gemeldet" in lauf.modell.await_args.kwargs["system"]
    assert NOTIZ in lauf.modell.await_args.kwargs["system"]
    zn._GEMELDET.clear()


async def test_notiz_netze():
    zn._GEMELDET.clear()
    verrat = "Für heute Abend: Er wünscht sich die Schürze, also trägt er sie, bis du sie ihm abnimmst."
    # Tarn-Netz: ein neuer Versuch, der saubere zählt
    lauf = _Lauf(["Für heute Abend: irgendwas", verrat, NOTIZ])
    assert await lauf() is True and lauf.modell.await_count == 3
    assert NOTIZ in lauf.senden.await_args.args[1]
    assert schablonen.TARN_NACHSATZ in lauf.modell.await_args_list[2].args[0]
    zn._GEMELDET.clear()
    # bleibt der Verrat, geht nichts raus
    lauf = _Lauf(["Für heute Abend: irgendwas", verrat, verrat])
    assert await lauf() is False and not lauf.senden.await_count
    # das gründliche Modell darf noch „nichts zu melden“ sagen
    lauf = _Lauf(["Für heute Abend: irgendwas", "KEINE"])
    assert await lauf() is False and not lauf.senden.await_count
    # berührt die Notiz eine Grenze, geht nichts raus
    lauf = _Lauf(["Für heute Abend: irgendwas", NOTIZ], grenze=[{"limit": "x", "quelle": "y", "matched_via": "z"}])
    assert await lauf() is False and not lauf.senden.await_count
    # ein Fehler im Modell verschluckt sich
    lauf = _Lauf([RuntimeError("weg")])
    assert await lauf() is False
    assert not zn._schon_gemeldet()


def test_notiz_sieht_seine_nachricht_nicht():
    # Tarnung: Die Notiz entsteht nur aus der Antwort der Herrin-Stimme.
    assert list(inspect.signature(zn.pruefe_und_melde).parameters) == ["bot", "herrin_antwort", "offene"]
    quelle = inspect.getsource(sk._post_reply_pipeline_inner)
    assert "zusage_notiz.pruefe_und_melde(bot, antwort, offene)" in quelle
    with open(sk.__file__, encoding="utf-8") as f:
        assert "context.bot, text, _vorher, response, offene_str if offene else \"\"))" in f.read()
    # der Prompt nennt keine Rollen-Wörter fest: er folgt der Konstellation des Paares
    with _Persona(dom_geschlecht="mann", sub_geschlecht="frau"):
        system = zn._system_prompt([])
        assert "Dem Dom selbst" in system and "der Sklavin" in system and "„sie\"" in system


# --------------------------------------------------------------------------
# 4 – „<Name> hier.“ als Einstieg
# --------------------------------------------------------------------------

def test_name_hier_als_einstieg():
    with _Persona(bot_name="Mira"):
        f = schablonen._eigener_name_entfernen
        assert f("Mira hier. Heute Abend setzt du ihn vor eine Prüfung.") == "Heute Abend setzt du ihn vor eine Prüfung."
        assert f("Hey Mira hier: Heute Abend setzt du ihn vor eine Prüfung.") == "Heute Abend setzt du ihn vor eine Prüfung."
        # wie bisher
        assert f("Mira, kurz und bündig: Er deckt heute den Tisch.") == "Kurz und bündig: Er deckt heute den Tisch."
        # „hier“ ohne Satzzeichen danach ist keine Anmeldung
        assert f("Mira hier drüben hat eine Idee für euch beide.") == "Hier drüben hat eine Idee für euch beide."


# --------------------------------------------------------------------------
# 5 – Uhrzeit im Vorschlag und in der Wett-Idee
# --------------------------------------------------------------------------

def test_vorschlag_kennt_die_uhrzeit():
    abend = datetime(2026, 1, 10, 18, 0, tzinfo=TZ)             # ein Samstag
    zeile = av._heute_zeile(abend)
    assert zeile.startswith("Heute ist Samstag, der 10.01.2026, 18:00 Uhr (Abend).")
    assert "die noch bevorsteht" in zeile
    _, prompt = fp.tiny_task_vorschlag(erfahrungsstand="x", level=2, interessen=[], sklave_vorlieben=[],
                                       sklave_hard_limits=[])
    assert " Uhr (" in prompt.split("\n", 1)[0]


def test_wett_idee_kennt_die_uhrzeit():
    abend = datetime(2026, 1, 10, 22, 5, tzinfo=TZ)
    assert wv._jetzt_zeile(abend) == "Jetzt ist Samstag, der 10.01.2026, 22:05 Uhr (Nacht)."
    nacht = datetime(2026, 1, 11, 0, 10, tzinfo=TZ)             # kurz nach Mitternacht, Sonntag
    zeile = wv._jetzt_zeile(nacht)
    assert zeile.startswith("Jetzt ist Sonntag, der 11.01.2026, 00:10 Uhr (Nacht).")
    assert "nach Mitternacht" in zeile and "HEUTE (Sonntag)" in zeile and "wäre erst Montag" in zeile
    _, prompt = fp.wett_idee(["Kaffee ans Bett"], [], ["Lesen"], [], jetzt=nacht)
    assert prompt.startswith(zeile + "\nVorlieben ")
    _, prompt = fp.wett_idee(["Kaffee ans Bett"], [], ["Lesen"], [], jetzt=abend)
    assert "nach Mitternacht" not in prompt


def main():
    for fn in (test_knopf_regel_ohne_inhalt, test_coach_lesart_laesst_die_erlaubte_richtung_durch,
               test_coach_lesart_bleibt_im_zweifel_treffer, test_andere_lesarten_unveraendert,
               test_wortschatz_luecken,
               test_coach_lesart_verdrahtet, test_prompt_verlangt_das_besitzwort, test_vorfilter,
               test_notiz_ohne_auftrag_und_in_der_laenge, test_notiz_sieht_seine_nachricht_nicht,
               test_name_hier_als_einstieg, test_vorschlag_kennt_die_uhrzeit, test_wett_idee_kennt_die_uhrzeit):
        fn()
        print(f"✅ {fn.__name__}")
    for coro in (test_generator_reicht_die_lesart_durch, test_notiz_ablauf, test_notiz_netze):
        asyncio.run(coro())
        print(f"✅ {coro.__name__}")
    print("\nAlle Tests zur Log-Durchsicht vom 04.12.–06.12.2026 grün.")


if __name__ == "__main__":
    main()
