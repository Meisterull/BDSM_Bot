"""
Regressions-Tests für den Vorlieben-Abgleich der Vorschläge (2026-11-12):
Dislikes aus mag_nicht_-Tags, Dislike-Detektor + Retry, Domina-Grenzen und
bereinigte Cluster-Beispiele im Prompt, Haltungs-Umschreibungen im Limits-Check,
belastbares Niedrig-Signal im Bewertungs-Kontext.

    python3 tests/test_vorlieben_abgleich.py
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tests import stubs  # noqa: E402

stubs.aktivieren()

from unittest.mock import AsyncMock, MagicMock  # noqa: E402

from bot.services import kategorie_logik, limits_check  # noqa: E402
from bot.services.db import auswertung as db_auswertung, kern as db_kern  # noqa: E402
from bot.prompts import followup as fp  # noqa: E402
from bot.scheduler import tiny_task  # noqa: E402


def test_dislikes_aus_tags():
    d = kategorie_logik.dislike_kategorien
    # Tag allein reicht – auch wenn die Zähler längst weggealtert sind
    assert d({"persoenlichkeit_tags": ["mag_nicht_Dienst", "mag_Pegging", "willig"]}) == ["Dienst"]
    # Zähler-Dislike bleibt, kein Doppel-Eintrag
    prof = {"kategorie_reaktionen": {"Dienst": {"positiv": 0, "negativ": 2}},
            "persoenlichkeit_tags": ["mag_nicht_Dienst"]}
    assert d(prof) == ["Dienst"]
    # Aktuell netto positive Zähler schlagen den alten Tag
    assert d({"kategorie_reaktionen": {"Dienst": {"positiv": 2, "negativ": 1}},
              "persoenlichkeit_tags": ["mag_nicht_Dienst"]}) == []
    # Ausdrücklicher Wunsch schlägt den Tag
    assert d({"wunsch_kategorien": ["Dienst"], "persoenlichkeit_tags": ["mag_nicht_Dienst"]}) == []
    # Robust gegen kaputte Einträge
    assert d({"persoenlichkeit_tags": [None, 7, "mag_nicht_"]}) == []
    assert d(None) == []


def test_dislike_treffer():
    t = kategorie_logik.dislike_treffer
    assert t("Er macht heute den Dienstboten für dich.", ["Dienst"]) == ["Dienst"]
    assert t("Er holt dir einen Kaffee aus der Küche.", ["Dienst"]) == ["Dienst"]
    assert t("Er putzt das Bad, bis du zufrieden bist.", ["Dienst"]) == ["Dienst"]
    # Die breite Einsortier-Tabelle (gehorsam/erlaubnis/warten) darf NICHT auslösen
    assert t("Am Dienstag wartet er gehorsam auf deine Erlaubnis.", ["Dienst"]) == []
    # Spielzeug-Namen und bildhafte Komposita sind kein Dienst
    assert t("Dann setzt du den Massager ein, daneben steht der Putzeimer.", ["Dienst"]) == []
    # Kategorien ohne eigene Marker: Keyword-Tabelle, aber nur am Wortanfang
    assert t("Zwanzig Hiebe mit der Peitsche.", ["Peitsche", "Dienst"]) == ["Peitsche"]
    assert t("", ["Dienst"]) == [] and t("egal", []) == []


def test_prompt_grenzen_und_cluster():
    basis = dict(erfahrungsstand="x", level=1, interessen=["Kontrolle"],
                 sklave_vorlieben=[], sklave_hard_limits=[], letzte_aufgaben=["vor 3 Tagen: A"])
    _s, ohne = fp.tiny_task_vorschlag(**basis)
    assert "Persönliche Grenzen" not in ohne
    assert "(Oral, Impact, Anbetung, Demütigung, Dienst, Orgasmus-Kontrolle …)" in ohne
    _s, mit = fp.tiny_task_vorschlag(
        **basis, sklave_dislike_kategorien=["Dienst"],
        domina_grenzen=["Brustanbetung (mag sie nicht)", "Haltungsübungen (mag sie nicht)"])
    assert "Persönliche Grenzen (NIEMALS vorschlagen" in mit
    assert "Brustanbetung (mag sie nicht), Haltungsübungen (mag sie nicht)" in mit
    assert "(Oral, Impact, Demütigung, Orgasmus-Kontrolle …)" in mit, mit
    assert "❌ Dienst" in mit
    # Wochenend-Variante nutzt denselben Kontext
    _s, ausf = fp.ausfuehrlicher_task_vorschlag(**basis, domina_grenzen=["Brustanbetung"])
    assert "Persönliche Grenzen" in ausf and "Anbetung," not in ausf


def test_lieblings_zeile_wertet_wunsch_nicht_ab():
    _s, prompt = fp.tiny_task_vorschlag(
        erfahrungsstand="x", level=1, interessen=[], sklave_vorlieben=[], sklave_hard_limits=[],
        sklave_wunsch_kategorien=["Pegging", "Spanking"],
        bewertungs_kontext="Aufgaben die der Domina zuletzt mehrfach weniger gefielen (1-2★): Pegging\n")
    assert "💚 Pegging (bleibt sein Wunsch" in prompt, prompt
    assert "schwach bewertet" not in prompt
    assert "💚 Spanking\n" in prompt


async def test_haltung_umschreibungen():
    gr = ["Haltung"]
    v = limits_check.verletzungen
    assert await v("Er sitzt da, die Knie zusammen und beide Hände auf den Oberschenkeln.", [], gr)
    assert await v("Er soll aufrecht sitzen und den Rücken gerade halten.", [], gr)
    assert await v("Er hält die Position, bis du nickst.", [], gr) == []  # bewusst nicht breiter
    assert await v("Er kniet vor dir, Hände auf dem Rücken.", [], gr) == []


async def test_bewertungs_kontext_schwelle_und_fenster():
    jetzt = datetime.now(timezone.utc)
    def p(kat, sterne, tage):
        return MagicMock(payload={"kategorie": kat, "domina_bewertung": sterne,
                                  "erteilt_am": (jetzt - timedelta(days=tage)).isoformat()})
    orig_aio, orig_mk = db_kern._aio, db_kern.mandanten_key
    db_kern.mandanten_key = lambda u: u
    try:
        # eine einzelne alte 1★ → kein Niedrig-Signal; 4★ bleibt
        db_kern._aio = AsyncMock(return_value=([p("Pegging", 1, 120), p("Spanking", 5, 200)], None))
        k = await db_auswertung.get_bewertungs_kontext("sklave")
        assert "weniger gefielen" not in k and "gut gefielen (4-5★): Spanking" in k, k
        # eine frische reicht nicht, zwei frische schon; alte zählen nicht mit
        db_kern._aio = AsyncMock(return_value=([p("Pegging", 1, 5), p("Pegging", 2, 90)], None))
        assert "weniger gefielen" not in await db_auswertung.get_bewertungs_kontext("sklave")
        db_kern._aio = AsyncMock(return_value=([p("Pegging", 1, 5), p("Pegging", 2, 40),
                                                p("allgemein", 1, 1), p("allgemein", 1, 2)], None))
        k = await db_auswertung.get_bewertungs_kontext("sklave")
        assert "der Domina zuletzt mehrfach weniger gefielen (1-2★): Pegging\n" in k, k
        # kaputtes Datum → kein Signal, kein Crash
        kaputt = [MagicMock(payload={"kategorie": "Pegging", "domina_bewertung": 1, "erteilt_am": x})
                  for x in ("", None)]
        db_kern._aio = AsyncMock(return_value=(kaputt, None))
        assert await db_auswertung.get_bewertungs_kontext("sklave") == ""
    finally:
        db_kern._aio, db_kern.mandanten_key = orig_aio, orig_mk


async def test_dislike_sichern():
    orig = tiny_task.limits_check.generate_mit_limit_retry
    schlecht = "Er macht heute den Dienstboten für dich."
    try:
        # kein Treffer → kein LLM-Call
        gen = AsyncMock(return_value="NEU")
        tiny_task.limits_check.generate_mit_limit_retry = gen
        assert await tiny_task._dislike_sichern("Zwanzig Hiebe.", "P", "S", [], [], ["Dienst"]) == "Zwanzig Hiebe."
        gen.assert_not_called()
        # Treffer → genau ein Retry, sauberer Neuversuch gewinnt
        gut = "Du lässt ihn zwanzig Hiebe mitzählen."
        gen = AsyncMock(return_value=gut)
        tiny_task.limits_check.generate_mit_limit_retry = gen
        assert await tiny_task._dislike_sichern(schlecht, "P", "S", [], [], ["Dienst"]) == gut
        assert gen.call_count == 1 and "ACHTUNG" in gen.call_args.args[0]
        # Retry bedient die Kategorie weiter / ist leer / wirft → Original bleibt
        for rueck in ("Er serviert dir den Kaffee.", None):
            tiny_task.limits_check.generate_mit_limit_retry = AsyncMock(return_value=rueck)
            assert await tiny_task._dislike_sichern(schlecht, "P", "S", [], [], ["Dienst"]) == schlecht
        tiny_task.limits_check.generate_mit_limit_retry = AsyncMock(side_effect=RuntimeError("x"))
        assert await tiny_task._dislike_sichern(schlecht, "P", "S", [], [], ["Dienst"]) == schlecht
        # Spannungsfeld (Domina 4-5★) ist ausdrücklich erlaubt → keine Prüfung
        gen = AsyncMock(return_value="NEU")
        tiny_task.limits_check.generate_mit_limit_retry = gen
        hoch = "Aufgaben die der Domina gut gefielen (4-5★): Dienst\n"
        assert await tiny_task._dislike_sichern(schlecht, "P", "S", [], [], ["Dienst"], hoch) == schlecht
        gen.assert_not_called()
    finally:
        tiny_task.limits_check.generate_mit_limit_retry = orig


def test_domina_signal_alter_und_gewicht():
    jetzt = datetime.now(timezone.utc)
    def sig(pos, neg, tage):
        return {"positiv": pos, "negativ": neg,
                "letztes_signal": (jetzt - timedelta(days=tage)).isoformat()}
    n = kategorie_logik.domina_netto_effektiv
    assert n(sig(1, 0, 10)) == 1 and n(sig(1, 0, 59)) == 1
    assert n(sig(1, 0, 61)) == 0                     # altes Einzelsignal verblasst
    assert n(sig(5, 0, 100)) == 4 and n(sig(5, 0, 400)) == 0
    assert n(sig(0, 2, 70)) == -1 and n(sig(0, 1, 70)) == 0
    assert n({"positiv": 2, "negativ": 0}) == 2      # ohne Zeitstempel unverändert
    assert n({"positiv": 2, "letztes_signal": "kaputt"}) == 2 and n(None) == 0
    praef = {"A": sig(1, 0, 5), "B": sig(5, 0, 5), "C": sig(1, 0, 200),
             "D": sig(0, 3, 5), "E": sig(0, 1, 5)}
    assert kategorie_logik.domina_praeferenz_rangliste(praef) == (["B", "A"], ["D", "E"])
    _s, prompt = fp.tiny_task_vorschlag(
        erfahrungsstand="x", level=1, interessen=[], sklave_vorlieben=[], sklave_hard_limits=[],
        domina_kategorie_praeferenzen=praef)
    assert "stärkstes Signal zuerst): gern übernommen: B, A – eher abgelehnt: D, E" in prompt, prompt
    assert "zuletzt gern" not in prompt
    # nur verblasste Signale → Zeile entfällt ganz
    _s, leer = fp.tiny_task_vorschlag(
        erfahrungsstand="x", level=1, interessen=[], sklave_vorlieben=[], sklave_hard_limits=[],
        domina_kategorie_praeferenzen={"C": sig(1, 0, 200)})
    assert "Vorschlags-Feedback" not in leer


def test_steuer_token_raus():
    from bot.services import grok
    o = grok.ohne_steuer_token
    assert o("Kerzen-Spiel am Abend<|eos|>") == "Kerzen-Spiel am Abend"
    assert o("<|im_start|>Text<|im_end|>") == "Text"
    assert o("Pfeil <| bleibt |> und a<b|c>d auch") == "Pfeil <| bleibt |> und a<b|c>d auch"
    assert o("") == "" and o(None) == ""


def test_falsche_freunde_im_keyword_match():
    km = kategorie_logik.keyword_match
    assert km("Dienstag – Strafe: zwanzig Zeilen abschreiben") == "Bestrafung"
    assert km("Er soll dich heute bedienen und dir dienen") == "Dienst"
    assert "Dienst" not in kategorie_logik.kategorien_in_text(
        "Dienstags regelmäßig, in der Regel abends – sie erwartet ihn")
    assert "Dienst" in kategorie_logik.kategorien_in_text("Er hält sich an jede Regel")


def test_tags_pflegen_verfall():
    jetzt = datetime.now(timezone.utc)
    alt = (jetzt - timedelta(days=200)).isoformat()
    frisch = (jetzt - timedelta(days=20)).isoformat()
    tp = kategorie_logik.tags_pflegen
    # ungestempelter Alt-Bestand: Frist läuft ab jetzt, Tag bleibt
    tags, seit, weg = tp(["mag_nicht_Dienst", "willig"], {}, jetzt)
    assert tags == ["mag_nicht_Dienst", "willig"] and weg == []
    assert seit == {"mag_nicht_Dienst": jetzt.isoformat()}
    # abgelaufen → raus, frischer bleibt, andere Tags unangetastet, Waisen-Stempel weg
    tags, seit, weg = tp(["mag_nicht_Dienst", "mag_nicht_CBT", "mag_Pegging"],
                         {"mag_nicht_Dienst": alt, "mag_nicht_CBT": frisch, "mag_nicht_Weg": alt}, jetzt)
    assert tags == ["mag_nicht_CBT", "mag_Pegging"] and weg == ["mag_nicht_Dienst"]
    assert seit == {"mag_nicht_CBT": frisch}
    # kaputter Stempel wird neu gesetzt statt zu crashen
    tags, seit, weg = tp(["mag_nicht_Dienst"], {"mag_nicht_Dienst": "kaputt"}, jetzt)
    assert tags == ["mag_nicht_Dienst"] and seit["mag_nicht_Dienst"] == jetzt.isoformat()
    # nach dem Verfall ist die Kategorie kein Dislike mehr
    assert kategorie_logik.dislike_kategorien({"persoenlichkeit_tags": ["mag_Pegging"]}) == []


def test_wett_idee_kennt_grenzen_und_abneigungen():
    _s, ohne = fp.wett_idee(sklave_vorlieben=["A"], sklave_hard_limits=[], domina_interessen=["B"])
    assert "Persönliche Grenzen" not in ohne and "lehnt" not in ohne
    _s, mit = fp.wett_idee(sklave_vorlieben=["A"], sklave_hard_limits=[], domina_interessen=["B"],
                           domina_grenzen=["Brustanbetung (mag sie nicht)"],
                           sklave_dislike_kategorien=["Dienst"])
    assert "Persönliche Grenzen der Domina (NIEMALS" in mit and "Brustanbetung (mag sie nicht)" in mit
    assert "lehnt der Sklave wiederholt ab: Dienst" in mit and "nie als Wett-Bedingung" in mit


def test_wett_fenster_ausserhalb_kinderfrei():
    """WETT_IMPULS_FENSTER: Wett-Zweige dürfen außerhalb der kinderfreien Zeiten
    raus, Quiz-Zweige nicht; ohne Fenster bleibt alles wie bisher."""
    from bot import config
    from bot.scheduler import basis, impulse
    from bot.handlers import quiz, wette
    from bot.services import paare, zeiten
    from bot.services.db import profile as db_profile
    gesendet = []
    alt = (config.SPIEL_IMPULS, config.SPIEL_IMPULS_QUIZ, config.SPIEL_IMPULS_CHANCE,
           config.SPIEL_IMPULS_FENSTER, config.WETT_IMPULS_FENSTER, basis._flow_aktiv,
           zeiten.ist_im_fenster, db_profile.get_user_profile, db_profile.patch_profile_fields,
           quiz.sende_spontane_frage, wette.angebots_lage, wette.sende_spontanes_angebot,
           impulse._impuls_claim, paare.sub_chat_id, paare.dom_chat_id)

    async def _profil(rolle):
        return {"kinderfreie_zeiten": ["KINDERFREI"]} if rolle == "domina" else {}

    async def _quiz(bot):
        gesendet.append("quiz"); return True

    async def _wette(bot):
        gesendet.append("wette"); return True

    async def _lage(profil, gruende=None):
        return "ok"
    offen = {"IMPULS": True, "KINDERFREI": False, "WETT": True}
    try:
        config.SPIEL_IMPULS, config.SPIEL_IMPULS_QUIZ, config.SPIEL_IMPULS_CHANCE = True, True, 1.0
        config.SPIEL_IMPULS_FENSTER = "IMPULS"
        basis._flow_aktiv = lambda *a, **k: False
        zeiten.ist_im_fenster = lambda jetzt, liste: any(offen.get(e, False) for e in liste) if liste else True
        db_profile.get_user_profile = _profil
        db_profile.patch_profile_fields = lambda *a, **k: _profil("x")
        quiz.sende_spontane_frage, wette.sende_spontanes_angebot, wette.angebots_lage = _quiz, _wette, _lage
        paare.sub_chat_id, paare.dom_chat_id = (lambda: "222"), (lambda: "111")

        def lauf():
            gesendet.clear(); impulse._impuls_claim = None
            asyncio.run(impulse.spiel_impuls_job(None))
            return list(gesendet)
        # kein Wett-Fenster konfiguriert + nicht kinderfrei → nichts (Bestand)
        config.WETT_IMPULS_FENSTER = ""
        assert lauf() == []
        # Wett-Fenster offen + nicht kinderfrei → nur die Wette, nie das Quiz
        config.WETT_IMPULS_FENSTER = "WETT"
        for _ in range(8):
            assert lauf() == ["wette"]
        # Wett-Fenster zu + nicht kinderfrei → nichts
        offen["WETT"] = False
        assert lauf() == []
        # kinderfrei → Quiz wieder im Pool
        offen["KINDERFREI"] = True
        assert {lauf()[0] for _ in range(30)} == {"quiz", "wette"}
        # außerhalb des Impuls-Fensters hilft auch das Wett-Fenster nicht
        offen.update(IMPULS=False, WETT=True)
        assert lauf() == []
    finally:
        (config.SPIEL_IMPULS, config.SPIEL_IMPULS_QUIZ, config.SPIEL_IMPULS_CHANCE,
         config.SPIEL_IMPULS_FENSTER, config.WETT_IMPULS_FENSTER, basis._flow_aktiv,
         zeiten.ist_im_fenster, db_profile.get_user_profile, db_profile.patch_profile_fields,
         quiz.sende_spontane_frage, wette.angebots_lage, wette.sende_spontanes_angebot,
         impulse._impuls_claim, paare.sub_chat_id, paare.dom_chat_id) = alt


async def test_ablehnung_nur_auf_belegte_kategorien():
    """Rückmeldungen der Domina treffen nur Etikett-Kategorien, die der Text
    wirklich umsetzt – nicht pauschal alle Etiketten der Vorauswahl."""
    from bot.handlers import tiny_task_feedback as tfb
    kl = kategorie_logik
    orig = (kl.grok.simple, kl.grok.clean_text, kl.record_domina_praeferenz)
    kl.grok.clean_text = lambda x: x
    etiketten = ["Spanking", "Pet_Play", "Peitsche"]
    text = "Zwanzig Hiebe mit der Peitsche, er zählt laut mit."
    try:
        # Urteil je Kategorie → nur die mit JA, in Etikett-Reihenfolge; Fremdes fällt raus
        kl.grok.simple = AsyncMock(return_value="peitsche: JA\nSpanking: ja\n- Pet_Play: NEIN\nErfundenes: JA")
        assert await kl.kategorien_im_text_belegt(text, etiketten) == ["Spanking", "Peitsche"]
        assert kl.grok.simple.call_args.kwargs.get("temperature") == 0
        # überall NEIN → nur noch der wörtliche Treffer
        alle_nein = "Spanking: NEIN\nPet_Play: NEIN\nPeitsche: NEIN"
        kl.grok.simple = AsyncMock(return_value=alle_nein)
        assert await kl.kategorien_im_text_belegt(text, etiketten) == ["Peitsche"]
        assert await kl.kategorien_im_text_belegt("Er räumt wortlos den Tisch ab.", etiketten) == []
        # unlesbare Antwort / Fehler → Keyword-Abgleich gegen die Etiketten
        for kaputt in (AsyncMock(return_value="Das ist schwer zu sagen"),
                       AsyncMock(side_effect=RuntimeError("x"))):
            kl.grok.simple = kaputt
            assert await kl.kategorien_im_text_belegt(text, etiketten) == ["Peitsche"]
        # ohne Text nichts zu prüfen → Etiketten unverändert, kein LLM-Call
        # Der Kosename der Sub-Seite geht neutralisiert an den Prüfer (auch
        # gebeugt) – ein bildhafter Name soll keine Kategorie „belegen".
        from bot.services import persona_config as _pc
        orig_anrede = _pc.sklave_anrede
        _pc.sklave_anrede = lambda: "Braver Kater"
        try:
            kl.grok.simple = AsyncMock(return_value=alle_nein)
            await kl.kategorien_im_text_belegt("Der Brave Kater zählt, dem Braven Kater reicht das.", etiketten)
            gesendet = kl.grok.simple.call_args.args[0]
            vorschlag = gesendet.split("Vorschlag:")[1]
            assert "Kater" not in gesendet and vorschlag.count("die Sub-Seite") == 2, gesendet
        finally:
            _pc.sklave_anrede = orig_anrede
        kl.grok.simple = AsyncMock()
        assert await kl.kategorien_im_text_belegt("", etiketten) == etiketten
        assert await kl.kategorien_im_text_belegt(text, []) == []
        kl.grok.simple.assert_not_called()

        # Handler: nur Belegtes wird gebucht; bleibt nichts übrig → gar keine Buchung
        gebucht = []

        async def _rec(kats, sig, thema_pause=False):
            gebucht.append((list(kats), sig))
        kl.record_domina_praeferenz = _rec
        kl.grok.simple = AsyncMock(return_value="Peitsche: JA\nSpanking: NEIN\nPet_Play: NEIN")
        await tfb._signal_verbuchen(text, etiketten, "abgelehnt")
        assert gebucht == [(["Peitsche"], "abgelehnt")], gebucht
        gebucht.clear()
        kl.grok.simple = AsyncMock(return_value=alle_nein)
        await tfb._signal_verbuchen("Er räumt wortlos den Tisch ab.", etiketten, "abgelehnt")
        assert gebucht == []
        # dasselbe für die positiven Signale
        kl.grok.simple = AsyncMock(return_value="Spanking: JA\nPeitsche: JA\nPet_Play: NEIN")
        await tfb._signal_verbuchen(text, etiketten, "genutzt")
        assert gebucht == [(["Spanking", "Peitsche"], "genutzt")], gebucht
    finally:
        kl.grok.simple, kl.grok.clean_text, kl.record_domina_praeferenz = orig


async def test_rollenspiel_szenarien_filter():
    """Die Rollenspiel-Idee lässt Szenarien aus, die eine Abneigung des Subs,
    ein Hard-Limit oder eine Grenze der Domina bedienen."""
    from bot.scheduler import tagesjobs
    from bot.handlers.rollenspiel import SZENARIEN_BIBLIOTHEK
    alle = list(SZENARIEN_BIBLIOTHEK.values())

    async def namen(profil, hl=(), gr=()):
        return [sz["name"] for sz in await tagesjobs._szenarien_erlaubt(alle, profil, list(hl), list(gr))]
    # ohne Einschränkung bleibt alles
    assert len(await namen({})) == len(alle)
    # Dienst-Abneigung: das Diener-Szenario fällt raus, die Inspektion bleibt
    ohne_dienst = await namen({"persoenlichkeit_tags": ["mag_nicht_Dienst"]})
    assert "Diener" not in ohne_dienst and "Inspektion" in ohne_dienst, ohne_dienst
    assert len(ohne_dienst) == len(alle) - 1
    # Abneigung über die Szenario-Kategorie
    assert "Bestrafungsraum" not in await namen({"persoenlichkeit_tags": ["mag_nicht_Bestrafung"]})
    # Grenze der Domina / Hard-Limit des Subs über den Szenario-Text
    assert "Verhör" not in await namen({}, gr=["Verhör"])
    assert "Inspektion" not in await namen({}, hl=["Inspektion"])
    # alles gesperrt → leer (der Job schlägt dann nichts vor)
    eng = [{"name": "Diener", "beschreibung": "Service", "vokabular": [], "aufgaben_kategorien": ["Dienst"]}]
    assert await tagesjobs._szenarien_erlaubt(eng, {"persoenlichkeit_tags": ["mag_nicht_Dienst"]}, [], []) == []


def test_selten_statt_nie():
    """Abneigung mit „selten"-Ausnahme: für Vorschläge an die Dom-Seite nicht
    gesperrt, aber stark gedämpft; überall sonst bleibt sie eine Abneigung."""
    kl = kategorie_logik
    basis = {"persoenlichkeit_tags": ["mag_nicht_Dienst", "mag_nicht_Spanking"]}
    assert kl.selten_kategorien(basis) == [] and set(kl.gesperrte_kategorien(basis)) == {"Dienst", "Spanking"}
    profil = dict(basis, selten_kategorien=["Dienst", "Facesitting"])
    # Nur echte Abneigungen können „selten" sein; dislike_kategorien bleibt unverändert
    assert kl.selten_kategorien(profil) == ["Dienst"]
    assert kl.gesperrte_kategorien(profil) == ["Spanking"]
    assert set(kl.dislike_kategorien(profil)) == {"Dienst", "Spanking"}
    assert "Dienst" in kl.waehlbare_kategorien(profil) and "Spanking" not in kl.waehlbare_kategorien(profil)
    # Auswahl: Spanking nie, Dienst deutlich seltener als eine neutrale Kategorie
    zaehler = {"Dienst": 0, "Spanking": 0, "Psycho": 0}
    for _ in range(2000):
        for k in kl.gewichtete_auswahl(profil, [], count=3):
            if k in zaehler:
                zaehler[k] += 1
    assert zaehler["Spanking"] == 0, zaehler
    assert 0 < zaehler["Dienst"] < zaehler["Psycho"] * 0.8, zaehler
    # Auch eine Nicht-Abneigung lässt sich dämpfen: bleibt wählbar und ohne
    # „Selten"-Hinweis im Prompt, wird aber seltener gezogen
    assert kl.gedaempfte_kategorien(profil) == ["Dienst", "Facesitting"]
    frei = {"selten_kategorien": ["Psycho"]}
    z2 = {"Psycho": 0, "Demütigung": 0}
    for _ in range(2000):
        for k in kl.gewichtete_auswahl(frei, [], count=3):
            if k in z2:
                z2[k] += 1
    assert 0 < z2["Psycho"] < z2["Demütigung"] * 0.8, z2
    assert kl.selten_kategorien(frei) == [] and "Psycho" in kl.waehlbare_kategorien(frei)
    # Prompt: als „Selten" markiert, nicht unter NIEMALS
    from bot.prompts import coach_persona
    block = coach_persona.sklaven_kontext_block(profil)
    niemals = next(z for z in block.splitlines() if "NIEMALS vorschlagen" in z)
    assert "Spanking" in niemals and "Dienst" not in niemals, niemals
    assert any(z.strip().startswith("Selten") and "Dienst" in z for z in block.splitlines()), block


def test_vorlieben_kuerzel_und_richtung():
    """Kürzel in Vorlieben-Zeilen treffen ihre Kategorie – aber nur als ganzes
    Wort und nur über vorliebe_kategorien, nicht im allgemeinen Stichwort-Abgleich."""
    kl = kategorie_logik
    assert kl.vorliebe_kategorien("NS") == {"Piss_Play"}
    assert kl.vorliebe_kategorien("Milking") == {"Prostatamassage"}
    assert kl.vorliebe_kategorien("lecken") == {"Arschanbetung", "Muschianbetung"}
    assert "Toiletten_Sklave" in kl.vorliebe_kategorien("KV")
    # keine Substring-Falle: „uns", „Konsequenz", „ablecken" sind keine Kürzel
    assert kl.vorliebe_kategorien("Zeit für uns beide") == set()
    assert "Piss_Play" not in kl.kategorien_in_text("NS") and "Piss_Play" not in kl.kategorien_in_text("eine Konsequenz für uns")
    # Hintern der Dom-Seite → Anbetung statt Anal; der eigene bleibt Anal
    assert kl.vorliebe_kategorien("Obst vom Hintern der Herrin naschen") == {"Arschanbetung"}
    assert "Anal" in kl.vorliebe_kategorien("mein Hintern wird gedehnt")


async def test_einsortierung_nach_haupt_handlung():
    """Die Kategorie folgt der Haupt-Handlung, nicht der Folge-Klausel; das LLM
    entscheidet, Stichworte sind Hinweis und Rückfall."""
    kl = kategorie_logik
    assert kl.haupt_handlung("Den Flur wischen – bei Unzufriedenheit zehn Hiebe mit dem Paddle.") \
        == "Den Flur wischen"
    assert kl.haupt_handlung("Jeden Morgen das Bett machen, Verstöße = Strafe") == "Jeden Morgen das Bett machen"
    assert kl.haupt_handlung("Abends aufräumen; Belohnung ist ein freier Abend") == "Abends aufräumen"
    assert kl.haupt_handlung("Gemeinsame Session am Abend mit 5 Hieben pro Laut und danach Ruhe") \
        == "Gemeinsame Session am Abend"
    assert kl.haupt_handlung("Kurz") == "Kurz"                      # nichts abzutrennen
    assert kl.haupt_handlung("Sonst gibt es nichts") == "Sonst gibt es nichts"   # zu wenig Rest → ganzer Text
    orig = kl.grok.simple
    try:
        gesehen = {}

        async def llm(user, **kw):
            gesehen["user"], gesehen["system"] = user, kw.get("system", "")
            return "Dienst"
        kl.grok.simple = llm
        assert await kl.klassifiziere("Den Flur wischen – bei Unzufriedenheit zehn Hiebe mit dem Paddle.") == "Dienst"
        # Die Folge-Klausel geht weder als Text noch als Stichwort-Hinweis ans LLM
        assert "Paddle" not in gesehen["user"] and "HAUPT-Handlung" in gesehen["system"], gesehen
        # LLM-Ausfall → erstes Stichwort der Haupt-Handlung, nicht der Folge
        async def kaputt(user, **kw):
            raise RuntimeError("x")
        kl.grok.simple = kaputt
        assert await kl.klassifiziere("Den Plug tragen – bei Unzufriedenheit zehn Hiebe mit dem Paddle.") == "Buttplug_Tragen"
        assert await kl.klassifiziere("Heute brav sein – bei Unzufriedenheit Paddle.") == "allgemein"
        # Körper der Dom-Seite: Anbetung statt Anal
        assert await kl.klassifiziere("Zehn Minuten lang meinen Hintern küssen.") == "Arschanbetung"
        assert await kl.klassifiziere("Sein Hintern bekommt heute den Finger.") == "Anal"
        # Phantom-Antwort → Rückfall
        async def phantom(user, **kw):
            return "Erfundenes"
        kl.grok.simple = phantom
        assert await kl.klassifiziere("Den Plug tragen bis zum Abend.") == "Buttplug_Tragen"
    finally:
        kl.grok.simple = orig


def _run():
    test_dislikes_aus_tags()
    test_dislike_treffer()
    test_prompt_grenzen_und_cluster()
    test_lieblings_zeile_wertet_wunsch_nicht_ab()
    asyncio.run(test_haltung_umschreibungen())
    asyncio.run(test_bewertungs_kontext_schwelle_und_fenster())
    asyncio.run(test_dislike_sichern())
    test_domina_signal_alter_und_gewicht()
    test_steuer_token_raus()
    test_falsche_freunde_im_keyword_match()
    test_tags_pflegen_verfall()
    test_wett_idee_kennt_grenzen_und_abneigungen()
    test_wett_fenster_ausserhalb_kinderfrei()
    asyncio.run(test_ablehnung_nur_auf_belegte_kategorien())
    asyncio.run(test_rollenspiel_szenarien_filter())
    test_selten_statt_nie()
    test_vorlieben_kuerzel_und_richtung()
    asyncio.run(test_einsortierung_nach_haupt_handlung())
    print("✅ Alle Vorlieben-Abgleich-Tests bestanden")


if __name__ == "__main__":
    _run()
