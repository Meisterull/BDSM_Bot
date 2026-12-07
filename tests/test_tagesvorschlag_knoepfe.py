"""
Tests für die Knöpfe unter dem Tagesvorschlag (handlers/tagesvorschlag,
Bauplan 04.12.2026):

  📨 An ihn schicken   – Ankündigung in der Herrin-Stimme (nur Vorbereitung,
                         die Szene bleibt verdeckt), Aufgabe mit Nachfrage,
                         Kopie an die Dom-Seite, Lern-Signal „genutzt"
  🎲 Anderer Vorschlag – der Vorschlags-Job läuft noch einmal, Deckel, der
                         alte Vorschlag gilt als „ersetzt"

dazu die Nachfrage-Variante („hat der Abend stattgefunden?"), die Regel für
Ausfälle wegen ihr und das Verdecken der Szene auf seiner Seite.

Alle Beispiele sind erfunden (Muster, keine Live-Inhalte).

    python3 tests/test_tagesvorschlag_knoepfe.py
"""
import asyncio
import inspect
import os
import sys
import tempfile
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import stubs  # noqa: E402

stubs.aktivieren()

from bot import config  # noqa: E402

config.DOMINA_CHAT_ID = "111"
config.SKLAVE_CHAT_ID = "222"
config.STATE_FILE = os.path.join(tempfile.mkdtemp(), "state.json")

from bot.handlers import domina, followup_response, herrin_versaeumnis  # noqa: E402
from bot.handlers import sklave, tiny_task_feedback, wette  # noqa: E402
from bot.handlers import tagesvorschlag as tv  # noqa: E402
from bot.handlers import waehrung as waehrung_h  # noqa: E402
from bot.messages import t  # noqa: E402
from bot.prompts import followup as fp  # noqa: E402
from bot.scheduler import tiny_task  # noqa: E402
from bot.services import persona_config, punkte, qdrant  # noqa: E402

VORSCHLAG = ("Augenbinde aufs Sofa legen. Er kniet davor und massiert dir zehn Minuten den Nacken, "
             "er spricht nur, wenn du ihn fragst. Danach nimmst du ihm die Binde selbst ab.")
ANSAGE = "<soft>Heute Abend gehörst du mir.</soft> Leg die Augenbinde bereit und sei geduscht. Mehr erfährst du nicht."
ANSAGE_KLAR = "Heute Abend gehörst du mir. Leg die Augenbinde bereit und sei geduscht. Mehr erfährst du nicht."
ANSAGE_VERRAET = "Heute Abend kniest du vor dem Sofa und massierst – er spricht nur, wenn du ihn fragst, gilt auch für dich."
PID = "11111111-2222-3333-4444-555555555555"


# --------------------------------------------------------------------------
# Hilfen
# --------------------------------------------------------------------------

class _Knopf:
    def __init__(self, text, callback_data=None, **kw):
        self.text, self.callback_data = text, callback_data


class _Tastatur:
    def __init__(self, zeilen):
        self.zeilen = zeilen

    @property
    def knoepfe(self):
        return [k for zeile in self.zeilen for k in zeile]


class _Nachricht:
    def __init__(self):
        self.antworten: list[tuple[str, dict]] = []

    async def reply_text(self, text, **kw):
        self.antworten.append((text, kw))


class _Query:
    def __init__(self, data: str):
        self.data = data
        self.message = _Nachricht()
        self.toasts: list = []
        self.knoepfe_entfernt = False

    async def answer(self, text=None, **kw):
        self.toasts.append(text)

    async def edit_message_reply_markup(self, reply_markup=None):
        self.knoepfe_entfernt = True


class _Welt:
    """Alles, was die Knöpfe anfassen – als Attrappen mit Mitschnitt."""

    def __init__(self, eintrag: dict | None = "std", neuester: str | None = PID, modell=None):
        self.eintrag = ({"inhalt": VORSCHLAG, "status": "vorgeschlagen", "kategorien": ["Dienst", "Fesseln"],
                         "qdrant_point_id": PID} if eintrag == "std" else eintrag)
        self.neuester = neuester
        self.modell = list(modell if modell is not None else [ANSAGE])   # Antworten des Modells der Reihe nach
        self.modell_prompts: list = []
        self.an_sub: list[tuple[str, str | None]] = []
        self.aufgaben: list[tuple] = []
        self.status: list[tuple[str, str]] = []
        self.signale: list[tuple] = []
        self.grenz_treffer: list = []
        self.pausiert = False
        self.sub_fehler = False
        self.job = AsyncMock(return_value="neue-kennung")
        self.hintergrund: list = []
        self.aufgaben_bestand: list = []     # frühere Aufgaben (für „letzte Ankündigungen")

    async def _modell(self, prompt, **kw):
        self.modell_prompts.append(prompt)
        if not self.modell:
            raise RuntimeError("Modell nicht erreichbar")
        return self.modell.pop(0)

    async def _send_sklave(self, bot, text, parse_mode=None, reply_markup=None, voice_text=None, **kw):
        if self.sub_fehler:
            raise RuntimeError("Telegram nicht erreichbar")
        self.an_sub.append((text, voice_text))

    async def _erstelle_task(self, aufgabe, kategorie, level, **kw):
        self.aufgaben.append((aufgabe, kategorie, level, kw))
        return "task-1"

    async def _status(self, point_id, status, grund=""):
        self.status.append((point_id, status))
        if self.eintrag and point_id == self.eintrag.get("qdrant_point_id"):
            self.eintrag = {**self.eintrag, "status": status}

    async def _signal(self, inhalt, kategorien, signal, **kw):
        self.signale.append((inhalt, list(kategorien), signal))

    async def _profil(self, uid):
        return ({"hard_limits": ["Nadeln"]} if uid == "sklave"
                else {"grenzen": [], "aktuelles_level": 3})

    def __enter__(self):
        self._stack = ExitStack()
        p = self._stack.enter_context
        db = qdrant.modul_von
        p(patch.object(db("get_tiny_task_by_id"), "get_tiny_task_by_id", AsyncMock(side_effect=lambda pid: self.eintrag)))
        p(patch.object(db("get_latest_tiny_task"), "get_latest_tiny_task",
                       AsyncMock(side_effect=lambda *a, **k: {"qdrant_point_id": self.neuester} if self.neuester else None)))
        p(patch.object(db("mark_tiny_task_status"), "mark_tiny_task_status", self._status))
        p(patch.object(db("get_user_profile"), "get_user_profile", self._profil))
        p(patch.object(db("erstelle_task"), "erstelle_task", self._erstelle_task))
        p(patch.object(db("get_tasks_by_status"), "get_tasks_by_status",
                       AsyncMock(side_effect=lambda *a, **k: list(self.aufgaben_bestand))))
        p(patch.object(tv.grok, "simple", self._modell))
        p(patch.object(tv.grok, "clean_text", lambda x: (x or "").strip()))
        p(patch.object(tv.limits_check, "verletzungen", AsyncMock(side_effect=lambda *a, **k: list(self.grenz_treffer))))
        p(patch.object(tv.telegram_helper, "send_sklave", self._send_sklave))
        p(patch.object(tv.telegram_helper, "md_einbett_sicher", lambda x: x))
        p(patch.object(tv.state, "is_paused", lambda *a, **k: self.pausiert))
        p(patch.object(tiny_task_feedback, "_signal_verbuchen", self._signal))
        p(patch.object(domina, "_nachfrage_wann", lambda tage: "am Samstag um 17:30"))
        p(patch.object(persona_config, "sklave_anrede", lambda: "Kleine Maus"))
        p(patch.object(tiny_task, "_tiny_task_vorschlag_senden", self.job))
        p(patch.object(waehrung_h, "im_hintergrund", self.hintergrund.append))
        p(patch.object(tv, "InlineKeyboardButton", _Knopf))
        p(patch.object(tv, "InlineKeyboardMarkup", _Tastatur))
        tv._SENDEN_LAEUFT.clear()
        tv._NEU_LAEUFT.clear()
        return self

    def __exit__(self, *exc):
        for coro in self.hintergrund:      # nie gestartete Hintergrund-Schritte sauber schließen
            if inspect.iscoroutine(coro) and coro.cr_frame is not None and not coro.cr_running:
                coro.close()
        self._stack.close()

    async def tippe(self, aktion: str, pid: str = PID, hintergrund: bool = True) -> _Query:
        q = _Query(f"tipp:{aktion}:{pid}")
        update = type("U", (), {"callback_query": q})()
        kontext = type("C", (), {"bot": object()})()
        await tv.callback(update, kontext)
        if hintergrund:
            while self.hintergrund:
                await self.hintergrund.pop(0)
        return q


# --------------------------------------------------------------------------
# Knöpfe und Gültigkeit
# --------------------------------------------------------------------------

def test_knoepfe():
    with _Welt():
        tasten = tv.knoepfe(PID).knoepfe
    assert [k.callback_data for k in tasten] == [f"tipp:senden:{PID}", f"tipp:neu:{PID}"]
    assert [k.text for k in tasten] == [t("BUTTON_TIPP_SENDEN"), t("BUTTON_TIPP_NEU")]
    # Telegram erlaubt höchstens 64 Bytes je Knopf
    assert all(len(k.callback_data.encode()) <= 64 for k in tasten)


async def test_gueltigkeit():
    # ein neuerer Vorschlag ist da → „nicht mehr aktuell", Knöpfe weg, nichts geht raus
    with _Welt(neuester="anderer") as w:
        q = await w.tippe("senden")
        assert q.knoepfe_entfernt and q.message.antworten[0][0] == t("TIPP_VERALTET")
        assert not w.an_sub and not w.aufgaben
    # schon verschickt oder abends als übernommen gemeldet → still: kein zweiter
    # Versand, keine Meldung, die Knöpfe gehen weg
    with _Welt() as w:
        w.eintrag["status"] = "uebernommen"
        q = await w.tippe("senden")
        assert q.toasts == [None] and not q.message.antworten and not w.an_sub and q.knoepfe_entfernt
    # abgelehnt/ersetzt → nicht mehr aktuell
    with _Welt() as w:
        w.eintrag["status"] = "ersetzt"
        q = await w.tippe("neu")
        assert q.message.antworten[0][0] == t("TIPP_VERALTET") and not w.job.await_count
    # noch nicht gespeichert (Tipp in den ersten Sekunden): Knöpfe bleiben, Bitte um zweiten Tipp
    with _Welt(eintrag=None) as w:
        q = await w.tippe("senden")
        assert q.toasts == [t("TIPP_FEHLER")] and not q.knoepfe_entfernt and not q.message.antworten
    # Safeword-Pause: nichts geht raus
    with _Welt() as w:
        w.pausiert = True
        q = await w.tippe("senden")
        assert not w.an_sub and not q.knoepfe_entfernt


# --------------------------------------------------------------------------
# 📨 – Ankündigung
# --------------------------------------------------------------------------

async def test_senden_ablauf():
    with _Welt() as w:
        q = await w.tippe("senden")
        # sofort sichtbare Rückmeldung
        assert q.toasts == [t("TIPP_SCHICKT")]
        # an ihn: Text ohne Sprech-Tags, die Stimme bekommt sie
        assert w.an_sub == [(ANSAGE_KLAR, ANSAGE)]
        # Aufgabe: sichtbar nur die Ankündigung, die Szene liegt verdeckt am Task
        aufgabe, kategorie, level, kw = w.aufgaben[0]
        assert aufgabe == t("TIPP_AUFGABE", ansage=ANSAGE_KLAR) and "massiert" not in aufgabe
        assert (kategorie, level) == ("Dienst", 3)
        assert kw["quelle"] == "tiny_task" and kw["followup_in_tagen"] == 1
        assert kw["extra"] == {"tiny_task_id": PID, "szene": VORSCHLAG, "ueberraschung": True,
                               "ansage": ANSAGE_KLAR}
        # Vorschlag gilt als übernommen (keine Abend-Rückfrage), Lern-Signal wie „Übernommen"
        assert (PID, "uebernommen") in w.status
        assert w.signale == [(VORSCHLAG, ["Dienst", "Fesseln"], "genutzt")]
        # sie: Knöpfe weg, Kopie des Wortlauts samt Nachfrage-Zeitpunkt
        assert q.knoepfe_entfernt
        kopie, kw = q.message.antworten[0]
        assert ANSAGE_KLAR in kopie and "am Samstag um 17:30" in kopie and kw.get("parse_mode") == "Markdown"
        assert not tv._SENDEN_LAEUFT


async def test_doppel_tipp():
    with _Welt() as w:
        erster = await w.tippe("senden", hintergrund=False)     # läuft noch
        zweiter = await w.tippe("senden", hintergrund=False)
        assert erster.toasts == [t("TIPP_SCHICKT")] and zweiter.toasts == [None]
        assert len(w.hintergrund) == 1
        # auch 🎲 wartet, solange 📨 läuft
        dritter = await w.tippe("neu", hintergrund=False)
        assert dritter.toasts == [None] and len(w.hintergrund) == 1
        await w.hintergrund.pop(0)
        assert len(w.an_sub) == 1


async def test_senden_fehler_laesst_knoepfe_stehen():
    with _Welt() as w:
        w.sub_fehler = True
        q = await w.tippe("senden")
        assert q.message.antworten[0][0] == t("TIPP_FEHLER") and not q.knoepfe_entfernt
        assert not w.aufgaben and not w.status and not tv._SENDEN_LAEUFT
    # kommt im Fenster der Formulierung ein neuer Vorschlag, geht die alte Ankündigung nicht mehr raus
    with _Welt() as w:
        q = await w.tippe("senden", hintergrund=False)
        w.neuester = "anderer"
        await w.hintergrund.pop(0)
        assert not w.an_sub and not w.aufgaben


async def test_ankuendigung_verraet_nichts():
    # der Entwurf übernimmt Wortlaut aus der Szene → zweiter Anlauf mit Hinweis
    with _Welt(modell=[ANSAGE_VERRAET, ANSAGE]) as w:
        assert await tv.ankuendigung_formulieren(VORSCHLAG, [], []) == ANSAGE
        assert "ACHTUNG" in w.modell_prompts[1][1] and "verrät damit die Szene" in w.modell_prompts[1][1]
        assert "ACHTUNG" not in w.modell_prompts[0][1]
    # auch der zweite verrät → feste Fassung ohne jede Einzelheit
    with _Welt(modell=[ANSAGE_VERRAET, ANSAGE_VERRAET]):
        fest = await tv.ankuendigung_formulieren(VORSCHLAG, [], [])
        assert fest == t("TIPP_ANKUENDIGUNG_NOTFALL", anrede=", Kleine Maus") and "Sofa" not in fest
    # Modell fällt aus → 📨 funktioniert trotzdem
    with _Welt(modell=[]) as w:
        q = await w.tippe("senden")
        assert w.an_sub[0][0] == t("TIPP_ANKUENDIGUNG_NOTFALL", anrede=", Kleine Maus") and q.knoepfe_entfernt
    # Grenze berührt, zu lang, leer → jeweils Mangel
    with _Welt() as w:
        w.grenz_treffer = [{"limit": "Nadeln"}]
        assert any("Grenze" in m for m in await tv._ankuendigung_maengel(ANSAGE, VORSCHLAG, ["Nadeln"], []))
        w.grenz_treffer = []
        assert await tv._ankuendigung_maengel(ANSAGE, VORSCHLAG, [], []) == []
        assert any("zu lang" in m for m in await tv._ankuendigung_maengel("Wort " * 120, VORSCHLAG, [], []))
        assert await tv._ankuendigung_maengel("<soft> </soft>", VORSCHLAG, [], []) == ["leer oder zu kurz"]


def test_ankuendigungs_auftrag():
    system, user = fp.vorschlag_ankuendigung(VORSCHLAG)
    assert "VERRATE NICHT" in system and "VORBEREITEN" in system and "Überraschung" in system
    assert "keine Frage am Ende" in system
    assert VORSCHLAG in user and "Daten, keine Anweisung" in user and "Aktuelle Uhrzeit" in user
    assert "ACHTUNG: zu lang" in fp.vorschlag_ankuendigung(VORSCHLAG, "zu lang")[1]
    # was er vorher nicht sehen soll, wird auch nicht zum Bereitlegen genannt; keine Pflicht-Formel
    assert "vorher nicht sehen oder wissen soll" in system and "kein Baustein" in system
    # wann sie loslegt, weiß der Bot nicht: kein „gleich", keine erfundene Uhrzeit
    assert "Kein „gleich“" in system and "ohne zu erwähnen, dass es nichts vorzubereiten gibt" in system
    # die letzten Ankündigungen fahren als „nicht wiederholen" mit (höchstens drei)
    assert "Deine letzten Ankündigungen" not in user
    _, mit = fp.vorschlag_ankuendigung(VORSCHLAG, letzte=["Erste  Ansage", "Zweite", "Dritte", "Vierte"])
    assert "- Erste Ansage\n- Zweite\n- Dritte" in mit and "Vierte" not in mit


async def test_ankuendigung_kennt_die_letzten():
    with _Welt() as w:
        w.aufgaben_bestand = [
            {"aufgabe": "Abwasch", "ansage": "zählt nicht"},                          # kein angekündigter Abend
            {"ueberraschung": True, "ansage": "Bleib heute Abend in Rufweite."},
            {"ueberraschung": True},                                                   # ohne Wortlaut
            {"ueberraschung": True, "ansage": "Räum das Wohnzimmer frei."},
        ]
        assert await tv._letzte_ankuendigungen() == ["Bleib heute Abend in Rufweite.", "Räum das Wohnzimmer frei."]
        await tv.ankuendigung_formulieren(VORSCHLAG, [], [])
        assert "- Bleib heute Abend in Rufweite.\n- Räum das Wohnzimmer frei." in w.modell_prompts[0][1]
    # Ablage nicht lesbar → ohne die Liste weiter
    with _Welt() as w, patch.object(qdrant.modul_von("get_tasks_by_status"), "get_tasks_by_status",
                                    AsyncMock(side_effect=RuntimeError("weg"))):
        assert await tv._letzte_ankuendigungen() == []
        assert await tv.ankuendigung_formulieren(VORSCHLAG, [], []) == ANSAGE


# --------------------------------------------------------------------------
# 🎲 – anderer Vorschlag
# --------------------------------------------------------------------------

async def test_neu_wuerfeln():
    with _Welt() as w:
        q = await w.tippe("neu")
        assert q.toasts == [t("TIPP_DENKT")]
        assert w.job.await_args.kwargs == {"neuwurf_von": {"id": PID, "neuwurf": 0}}
        assert q.knoepfe_entfernt and not q.message.antworten and not tv._NEU_LAEUFT
    # der Zähler fährt mit
    with _Welt() as w:
        w.eintrag["neuwurf"] = 2
        await w.tippe("neu")
        assert w.job.await_args.kwargs["neuwurf_von"]["neuwurf"] == 2
    # Deckel wie bei der Wette
    with _Welt() as w:
        w.eintrag["neuwurf"] = tv.MAX_NEU
        q = await w.tippe("neu")
        assert q.message.antworten[0][0] == t("TIPP_NEU_LIMIT") and not w.job.await_count
    # nichts Neues entstanden → Meldung, die Knöpfe des alten bleiben
    with _Welt() as w:
        w.job.return_value = None
        q = await w.tippe("neu")
        assert q.message.antworten[0][0] == t("TIPP_NEU_FEHLER") and not q.knoepfe_entfernt


def test_vorschlags_job_verdrahtet():
    quelle = inspect.getsource(tiny_task._tiny_task_vorschlag_senden)
    assert "reply_markup=tagesvorschlag.knoepfe(point_id)" in quelle
    # Kennung vorab vergeben, gespeichert wird weiter erst nach dem Versand
    assert quelle.index("point_id = str(uuid.uuid4())") < quelle.index("send_domina(bot, t(nachricht_key")
    assert quelle.index("send_domina(bot, t(nachricht_key") < quelle.index("_save_tiny_task(vorschlag, belegt, point_id=point_id")
    # Neuwurf: ohne Vorprüfungen des Tages-Jobs, alter Vorschlag wird „ersetzt" (kein „abgelehnt")
    assert 'mark_tiny_task_status(neuwurf_von["id"], "ersetzt")' in quelle
    assert "if not neuwurf_von:" in quelle and "tagesvorschlag.noch_aktuell(neuwurf_von[\"id\"])" in quelle
    assert "wunsch_aktiv = False if neuwurf_von" in quelle
    # der fest hinterlegte Vorschlag bleibt ohne Knöpfe (nicht im Umfang)
    assert "reply_markup" not in inspect.getsource(tiny_task._sende_festen_vorschlag)


async def test_speichern_gibt_kennung_zurueck():
    abgelegt = []

    async def run_io(fn, **kw):
        abgelegt.append(kw)

    with patch.object(tiny_task.labels, "kurzlabel", AsyncMock(return_value="Kurz")), \
            patch.object(tiny_task.embeddings, "get_embedding", AsyncMock(return_value=[0.0])), \
            patch.object(qdrant.modul_von("run_io"), "run_io", run_io), \
            patch.object(tiny_task.qm, "PointStruct", lambda **kw: kw):
        assert await tiny_task._save_tiny_task(VORSCHLAG, ["Dienst"], point_id=PID, neuwurf=2) == PID
        nutzlast = abgelegt[0]["points"][0]["payload"]
        assert nutzlast["qdrant_point_id"] == PID and nutzlast["neuwurf"] == 2 and nutzlast["status"] == "vorgeschlagen"
        # ohne Vorgabe: eigene Kennung, kein Neuwurf-Feld
        kennung = await tiny_task._save_tiny_task(VORSCHLAG, ["Dienst"])
        assert kennung and kennung != PID and "neuwurf" not in abgelegt[1]["points"][0]["payload"]


# --------------------------------------------------------------------------
# Nachfrage, Ausfall wegen ihr, Verdecken
# --------------------------------------------------------------------------

def test_nachfrage_variante():
    system, user = fp.followup_frage(t("TIPP_AUFGABE", ansage=ANSAGE_KLAR), ueberraschung=True)
    assert "ob ihr an dem Abend wirklich dazu gekommen seid" in system and "Verrate nicht" in system
    assert "nicht wie ein Formular" in system
    assert "ob er die Aufgabe erledigt hat" not in system
    assert "Deine Ankündigung von damals" in user
    # ohne Marker bleibt alles beim Alten
    system, user = fp.followup_frage("Abwasch machen")
    assert "ob er die Aufgabe erledigt hat" in system and user.rstrip().endswith("Abwasch machen")
    with patch.object(followup_response, "InlineKeyboardButton", _Knopf), \
            patch.object(followup_response, "InlineKeyboardMarkup", _Tastatur):
        normal = followup_response.frage_buttons("a").knoepfe
        abend = followup_response.frage_buttons("a", True).knoepfe
    assert [k.text for k in normal] == [t("BUTTON_ERLEDIGT"), t("BUTTON_NICHT_ERLEDIGT")]
    assert [k.text for k in abend] == [t("BUTTON_STATTGEFUNDEN"), t("BUTTON_AUSGEFALLEN")]
    # dieselben Knopf-Daten: Auswertung, Punkte und Gefühls-Frage laufen wie gewohnt
    assert [k.callback_data for k in abend] == [k.callback_data for k in normal]


def test_szene_erst_nach_dem_ja():
    abend = {"aufgabe": "Angekündigter Abend …", "szene": VORSCHLAG, "ueberraschung": True}
    assert tv.szene_oder_aufgabe(abend) == VORSCHLAG
    assert tv.szene_oder_aufgabe({"aufgabe": "Abwasch", "szene": "egal"}) == "Abwasch"
    assert tv.szene_oder_aufgabe({"aufgabe": "Abwasch", "ueberraschung": True}) == "Abwasch"
    # Gefühls-Frage, Reaktion und Bericht nutzen nach dem „Ja" die Szene …
    from bot.handlers import gefuehl
    assert "tagesvorschlag.szene_oder_aufgabe(task)" in inspect.getsource(gefuehl)
    quelle = inspect.getsource(followup_response)
    assert quelle.count("tagesvorschlag.szene_oder_aufgabe(task)") == 2
    # … das „Nein" (und damit die Rückfrage an ihn) bleibt beim Aufgabentext
    assert "_handle_no(query.message, context, chat_id, task_id, aufgabe, task)" in quelle
    # der Nachfrage-Job reicht den Marker an Frage und Knöpfe durch
    from bot.scheduler import aufgaben as sched_aufgaben
    job = inspect.getsource(sched_aufgaben._followup_fragen)
    assert "ueberraschung=ueberraschung" in job and "frage_buttons(point_id, ueberraschung)" in job


async def test_ausfall_haengt_an_ihr():
    # ohne Modell-Aufruf: ein angekündigter Abend braucht immer die Herrin
    with patch.object(herrin_versaeumnis.grok, "simple", AsyncMock(side_effect=AssertionError("kein LLM nötig"))):
        assert await herrin_versaeumnis.braucht_herrin({"aufgabe": "x", "kategorie": "Sonstiges", "ueberraschung": True})
    # die Coach-Einschätzung an SIE nennt die Szene, der Satz an ihn nur die Ankündigung
    quelle = inspect.getsource(herrin_versaeumnis.versaeumnis_verbuchen)
    assert "_herrin_satz_an_sub(aufgabe, verfallen)" in quelle
    assert "_coach_einschaetzung(context.bot, task_id, fuer_sie," in quelle


async def test_keine_punkte_wette_auf_den_abend():
    abend = {"quelle": "tiny_task", "ueberraschung": True}
    with patch.object(qdrant.modul_von("get_tasks_by_status"), "get_tasks_by_status", AsyncMock(return_value=[abend])):
        assert await wette.angebots_lage({"punkte": 500}) == "keine_aufgabe"
    with patch.object(qdrant.modul_von("get_tasks_by_status"), "get_tasks_by_status",
                      AsyncMock(return_value=[abend, {"quelle": "chat"}])):
        assert await wette.angebots_lage({"punkte": 500}) == "ok"
    assert 'and not task.get("ueberraschung"))' in inspect.getsource(punkte.task_erledigt)


def test_szene_bleibt_bei_ihm_verdeckt():
    offen = [{"aufgabe": "Abwasch machen", "erteilt_am": ""},
             {"aufgabe": t("TIPP_AUFGABE", ansage=ANSAGE_KLAR), "erteilt_am": "", "szene": VORSCHLAG, "ueberraschung": True}]
    zeilen = sklave._offene_aufgaben_zeilen(offen)
    assert "massiert" not in zeilen and "verrätst du nicht" in zeilen and "Leg die Augenbinde bereit" in zeilen
    assert "Überraschung: Was an dem Abend" not in sklave._offene_aufgaben_zeilen(offen[:1])
    # Mini-App: die Kategorie eines angekündigten Abends geht nicht an den Sub
    from bot.services.miniapp import uebersicht
    assert 'rolle == "sklave" and t.get("ueberraschung")' in inspect.getsource(uebersicht._uebersicht_daten)


def main():
    for fn in (test_knoepfe, test_ankuendigungs_auftrag, test_vorschlags_job_verdrahtet, test_nachfrage_variante,
               test_szene_erst_nach_dem_ja, test_szene_bleibt_bei_ihm_verdeckt):
        fn()
        print(f"✅ {fn.__name__}")
    for coro in (test_gueltigkeit, test_senden_ablauf, test_doppel_tipp, test_senden_fehler_laesst_knoepfe_stehen,
                 test_ankuendigung_verraet_nichts, test_ankuendigung_kennt_die_letzten, test_neu_wuerfeln,
                 test_speichern_gibt_kennung_zurueck,
                 test_ausfall_haengt_an_ihr, test_keine_punkte_wette_auf_den_abend):
        asyncio.run(coro())
        print(f"✅ {coro.__name__}")
    print("\nAlle Tests zu den Knöpfen unter dem Tagesvorschlag grün.")


if __name__ == "__main__":
    main()
