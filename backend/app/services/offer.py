"""The one package every email offers, in the recipient's language.

The price and what it includes are fixed by the owner, so they are written here and added by
the template, never by the model (which could change the price or invent terms).
"""

from __future__ import annotations

from typing import Any

from app.config import Settings

# (heading, sentence) per language; {price} is filled in.
OFFER: dict[str, tuple[str, str]] = {
    "en": ("Our offer: everything for {price} USD",
           "Logo design with the source files, website design with the full source code, "
           "development, hosting and deployment. All of it for {price} USD."),
    "de": ("Unser Angebot: alles für {price} USD",
           "Logodesign mit Quelldateien, Webdesign mit dem kompletten Quellcode, Entwicklung, "
           "Hosting und Veröffentlichung. Alles zusammen für {price} USD."),
    "fr": ("Notre offre : tout pour {price} USD",
           "Création du logo avec les fichiers sources, design du site avec tout le code source, "
           "développement, hébergement et mise en ligne. Le tout pour {price} USD."),
    "es": ("Nuestra oferta: todo por {price} USD",
           "Diseño del logotipo con los archivos fuente, diseño web con todo el código fuente, "
           "desarrollo, alojamiento y puesta en marcha. Todo por {price} USD."),
    "it": ("La nostra offerta: tutto a {price} USD",
           "Design del logo con i file sorgente, design del sito con tutto il codice sorgente, "
           "sviluppo, hosting e pubblicazione. Tutto incluso a {price} USD."),
    "nl": ("Ons aanbod: alles voor {price} USD",
           "Logo-ontwerp met de bronbestanden, webdesign met de volledige broncode, ontwikkeling, "
           "hosting en livegang. Alles samen voor {price} USD."),
    "pt": ("A nossa oferta: tudo por {price} USD",
           "Design do logótipo com os ficheiros-fonte, design do website com todo o código-fonte, "
           "desenvolvimento, alojamento e publicação. Tudo por {price} USD."),
    "pl": ("Nasza oferta: wszystko za {price} USD",
           "Projekt logo z plikami źródłowymi, projekt strony z pełnym kodem źródłowym, wykonanie "
           "strony, hosting i wdrożenie. Wszystko razem za {price} USD."),
    "sv": ("Vårt erbjudande: allt för {price} USD",
           "Logotypdesign med källfilerna, webbdesign med hela källkoden, utveckling, webbhotell "
           "och publicering. Allt tillsammans för {price} USD."),
    "da": ("Vores tilbud: det hele for {price} USD",
           "Logodesign med kildefilerne, webdesign med hele kildekoden, udvikling, hosting og "
           "lancering. Det hele for {price} USD."),
    "nb": ("Vårt tilbud: alt for {price} USD",
           "Logodesign med kildefilene, webdesign med hele kildekoden, utvikling, hosting og "
           "publisering. Alt sammen for {price} USD."),
    "fi": ("Tarjouksemme: kaikki {price} USD:llä",
           "Logosuunnittelu lähdetiedostoineen, verkkosivujen suunnittelu koko lähdekoodeineen, "
           "toteutus, hosting ja julkaisu. Kaikki yhteensä {price} USD."),
    "cs": ("Naše nabídka: vše za {price} USD",
           "Návrh loga se zdrojovými soubory, návrh webu s kompletním zdrojovým kódem, vývoj, "
           "hosting a spuštění. Vše dohromady za {price} USD."),
    "ro": ("Oferta noastră: totul pentru {price} USD",
           "Design de logo cu fișierele sursă, design de site cu tot codul sursă, dezvoltare, "
           "găzduire și lansare. Totul pentru {price} USD."),
    "el": ("Η προσφορά μας: όλα με {price} USD",  # noqa: RUF001  (Greek text)
           "Σχεδιασμός λογότυπου με τα αρχεία πηγής, σχεδιασμός ιστοτόπου με όλο τον πηγαίο "
           "κώδικα, ανάπτυξη, φιλοξενία και δημοσίευση. Όλα μαζί με {price} USD."),
    "hu": ("Ajánlatunk: minden {price} USD-ért",
           "Logótervezés a forrásfájlokkal, weboldaltervezés a teljes forráskóddal, fejlesztés, "
           "tárhely és élesítés. Mindez együtt {price} USD-ért."),
}  # fmt: skip


def _code(language: str | None) -> str:
    code = (language or "en").split("-")[0].lower()
    return "nb" if code == "no" else code


def offer(language: str | None, price: int) -> dict[str, str]:
    """{"title", "text"} for the email template, in the language (English when not listed)."""
    title, text = OFFER.get(_code(language), OFFER["en"])
    return {"title": title.format(price=price), "text": text.format(price=price)}


def offer_props(settings: Settings, language: str | None) -> dict[str, Any]:
    return offer(language, settings.offer_price_usd)
