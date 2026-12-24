"""A launch from the LMS that LAMB cannot open tells the person what to do (#586).

Before, a wrong key or secret answered `{"detail":"Invalid consumer key"}` to a teacher in a
browser. The page says what LAMB received, who can fix it and where, in the language of the
launch. It never shows a secret, and it does not show the key LAMB expects.
"""
import os

from fastapi.templating import Jinja2Templates

templates = Jinja2Templates(directory=[os.path.abspath("lamb/templates")])

TEXTS = {
    "en": {
        "title": "LAMB could not open this activity",
        "anyone": "If you are a teacher or a student, show this page to the person who manages the LMS at your institution.",
        "wrong_key": ("The LMS sent the key “{key}”. It is not the key this LAMB expects.",
                      "LMS administrator: open the settings of the LAMB tool in the LMS and enter the key and the secret that the LAMB administrator gives you.",
                      "LAMB administrator: the key and the secret are in Admin → LTI Settings. What is saved there replaces the values in the server's configuration file."),
        "wrong_secret": ("The LMS and LAMB do not have the same secret for the key “{key}”.",
                         "LMS administrator: enter in the LAMB tool the secret that the LAMB administrator gives you.",
                         "LAMB administrator: the secret is in Admin → LTI Settings. If it is right, check LAMB's public address: behind a proxy, LAMB must know the address the LMS calls."),
        "creator_key": ("The LMS sent the key “{key}”. No organization in this LAMB uses it.",
                        "LMS administrator: enter in the LAMB Creator tool the key and the secret of your organization.",
                        "Organization administrator: the key and the secret of the LAMB Creator tool are in your organization's settings in LAMB."),
        "creator_secret": ("The LMS and LAMB do not have the same secret for the key “{key}”.",
                           "LMS administrator: enter in the LAMB Creator tool the secret of your organization.",
                           "Organization administrator: the secret of the LAMB Creator tool is in your organization's settings in LAMB."),
        "not_configured": ("This LAMB has no key and secret for LMS activities yet.", "",
                           "LAMB administrator: set them in Admin → LTI Settings."),
        "stale_launch": ("This launch from the LMS was already used or is more than a few minutes old, so LAMB did not open it. Go back to the course and open the activity again.",
                         "LMS administrator: if it happens every time, check that the clock of the LMS server is right.",
                         "LAMB administrator: a launch is accepted once, within the time set in LTI_MAX_LAUNCH_AGE_SECONDS (ten minutes by default). Check the clock of the LAMB server."),
        "weak_secret": ("This LAMB does not open activities because its LTI secret is not safe: it is an example value, it equals the key, or it is too short.",
                        "LMS administrator: when the LAMB administrator gives you a new secret, enter it in the LAMB tool.",
                        "LAMB administrator: set a new secret of at least 16 characters in Admin → LTI Settings, and give it to the LMS administrator."),
        "creator_weak_secret": ("This LAMB does not open LAMB Creator for the key “{key}” because the secret of that organization is not safe: it is an example value, it equals the key, or it is too short.",
                                "LMS administrator: when the organization gives you a new secret, enter it in the LAMB Creator tool.",
                                "Organization administrator: set a new secret of at least 16 characters in your organization's settings in LAMB, and give it to the LMS administrator."),
        "other_lms_name": ("This LMS calls itself “{key}” on LTI 1.3, and its organization in LAMB belongs to an LMS with another name.",
                "LMS administrator: tell the LAMB administrator whether this is the same LMS. Moodle names itself by its address or by a site id, and each tool can use a different one.",
                "LAMB administrator: if it is the same LMS, write the name the organization already has in LMS installation, in the LTI 1.3 registration."),
        "unknown_organization": ('The LMS asked for LAMB Creator in the organization “{key}”, which this LAMB does not have or which this LMS may not use.',
                'LMS administrator: in the custom parameters of the tool, write organization= followed by the short name of the organization in LAMB.',
                "LAMB administrator: the short name is in the organization's settings, and the LTI 1.3 registration of this LMS must list the organization."),
        "unknown_assistant": ('The LMS asked for the published assistant “{key}”, which this LAMB does not have or which this LMS may not use.',
                'LMS administrator: in the custom parameters of the tool, write assistant= followed by the LTI key shown when the assistant was published.',
                'Teacher: check that the assistant is still published. Its organization must be listed in the LTI 1.3 registration of this LMS.'),
        "unknown_entry": ('The LMS asked for the LAMB tool “{key}”, which does not exist.',
                'LMS administrator: the custom parameter lamb_tool takes creator or assistant. Leave it out for LAMB activities.',
                ''),
        "missing_user_id": ("The LMS did not say who you are (the user identifier of the launch), so LAMB cannot keep your conversations for you.",
                "LMS administrator: the LAMB tool must receive the user's identifier. In LTI 1.1 it is the user_id field, which Moodle always sends; in LTI 1.3 the launch must not be anonymous.",
                "LAMB administrator: this launch is refused on purpose. Without a stable identifier a student could not find their history again."),
        "activity_unavailable": ("This activity is unavailable. Return to your course and check with your teacher.", "", ""),
        "not_instructor": ("LAMB Creator opens from the LMS for teachers only, and your role in this course is not a teacher's.",
                '',
                'Teacher: open the link with your teacher role in the course.'),
    },
    "es": {
        "title": "LAMB no ha podido abrir esta actividad",
        "anyone": "Si eres docente o estudiante, enseña esta página a la persona que administra el LMS en tu institución.",
        "wrong_key": ("El LMS ha enviado la clave «{key}». No es la clave que este LAMB espera.",
                      "Administrador del LMS: abre la configuración de la herramienta LAMB en el LMS e introduce la clave y el secreto que te dé el administrador de LAMB.",
                      "Administrador de LAMB: la clave y el secreto están en Admin → LTI Settings. Lo que se guarda ahí sustituye a los valores del archivo de configuración del servidor."),
        "wrong_secret": ("El LMS y LAMB no tienen el mismo secreto para la clave «{key}».",
                         "Administrador del LMS: introduce en la herramienta LAMB el secreto que te dé el administrador de LAMB.",
                         "Administrador de LAMB: el secreto está en Admin → LTI Settings. Si es correcto, comprueba la dirección pública de LAMB: detrás de un proxy, LAMB debe conocer la dirección a la que llama el LMS."),
        "creator_key": ("El LMS ha enviado la clave «{key}». Ninguna organización de este LAMB la usa.",
                        "Administrador del LMS: introduce en la herramienta LAMB Creator la clave y el secreto de tu organización.",
                        "Administrador de la organización: la clave y el secreto de la herramienta LAMB Creator están en los ajustes de tu organización en LAMB."),
        "creator_secret": ("El LMS y LAMB no tienen el mismo secreto para la clave «{key}».",
                           "Administrador del LMS: introduce en la herramienta LAMB Creator el secreto de tu organización.",
                           "Administrador de la organización: el secreto de la herramienta LAMB Creator está en los ajustes de tu organización en LAMB."),
        "not_configured": ("Este LAMB todavía no tiene clave ni secreto para las actividades del LMS.", "",
                           "Administrador de LAMB: defínelos en Admin → LTI Settings."),
        "stale_launch": ("Este lanzamiento desde el LMS ya se había usado o tiene más de unos minutos, y LAMB no lo ha abierto. Vuelve al curso y abre la actividad de nuevo.",
                         "Administrador del LMS: si ocurre siempre, comprueba que el reloj del servidor del LMS está en hora.",
                         "Administrador de LAMB: un lanzamiento se acepta una sola vez, dentro del tiempo fijado en LTI_MAX_LAUNCH_AGE_SECONDS (diez minutos por defecto). Comprueba el reloj del servidor de LAMB."),
        "weak_secret": ("Este LAMB no abre actividades porque su secreto LTI no es seguro: es un valor de ejemplo, es igual a la clave o es demasiado corto.",
                        "Administrador del LMS: cuando el administrador de LAMB te dé un secreto nuevo, introdúcelo en la herramienta LAMB.",
                        "Administrador de LAMB: define un secreto nuevo de al menos 16 caracteres en Admin → LTI Settings y dáselo al administrador del LMS."),
        "creator_weak_secret": ("Este LAMB no abre LAMB Creator para la clave «{key}» porque el secreto de esa organización no es seguro: es un valor de ejemplo, es igual a la clave o es demasiado corto.",
                                "Administrador del LMS: cuando la organización te dé un secreto nuevo, introdúcelo en la herramienta LAMB Creator.",
                                "Administrador de la organización: define un secreto nuevo de al menos 16 caracteres en los ajustes de tu organización en LAMB y dáselo al administrador del LMS."),
        "other_lms_name": ("Este LMS se llama «{key}» en LTI 1.3, y su organización en LAMB pertenece a un LMS con otro nombre.",
                "Administrador del LMS: di al administrador de LAMB si es el mismo LMS. Moodle se identifica con su dirección o con un identificador de sitio, y cada herramienta puede usar uno distinto.",
                "Administrador de LAMB: si es el mismo LMS, escribe el nombre que ya tiene la organización en LMS installation, en el registro LTI 1.3."),
        "unknown_organization": ('El LMS ha pedido LAMB Creator en la organización «{key}», que este LAMB no tiene o que este LMS no puede usar.',
                'Administrador del LMS: en los parámetros personalizados de la herramienta, escribe organization= seguido del nombre corto de la organización en LAMB.',
                'Administrador de LAMB: el nombre corto está en los ajustes de la organización, y el registro LTI 1.3 de este LMS debe incluir la organización.'),
        "unknown_assistant": ('El LMS ha pedido el asistente publicado «{key}», que este LAMB no tiene o que este LMS no puede usar.',
                'Administrador del LMS: en los parámetros personalizados de la herramienta, escribe assistant= seguido de la clave LTI que se mostró al publicar el asistente.',
                'Docente: comprueba que el asistente sigue publicado. Su organización debe estar incluida en el registro LTI 1.3 de este LMS.'),
        "unknown_entry": ('El LMS ha pedido la herramienta de LAMB «{key}», que no existe.',
                'Administrador del LMS: el parámetro personalizado lamb_tool admite creator o assistant. Para las actividades de LAMB, no lo pongas.',
                ''),
        "missing_user_id": ("El LMS no ha dicho quién eres (el identificador de usuario del lanzamiento), y LAMB no puede guardarte las conversaciones.",
                "Administrador del LMS: la herramienta LAMB debe recibir el identificador del usuario. En LTI 1.1 es el campo user_id, que Moodle siempre envía; en LTI 1.3 el lanzamiento no puede ser anónimo.",
                "Administrador de LAMB: este lanzamiento se rechaza a propósito. Sin un identificador estable, un estudiante no podría volver a encontrar su historial."),
        "activity_unavailable": ("Esta actividad no está disponible. Vuelve al curso y consulta con tu docente.", "", ""),
        "not_instructor": ('LAMB Creator solo se abre desde el LMS para docentes, y tu papel en este curso no es el de docente.',
                '',
                'Docente: abre el enlace con tu papel de docente en el curso.'),
    },
    "ca": {
        "title": "LAMB no ha pogut obrir aquesta activitat",
        "anyone": "Si ets docent o estudiant, ensenya aquesta pàgina a la persona que administra l’LMS a la teva institució.",
        "wrong_key": ("L’LMS ha enviat la clau «{key}». No és la clau que aquest LAMB espera.",
                      "Administrador de l’LMS: obre la configuració de l’eina LAMB a l’LMS i introdueix-hi la clau i el secret que et doni l’administrador de LAMB.",
                      "Administrador de LAMB: la clau i el secret són a Admin → LTI Settings. El que s’hi desa substitueix els valors del fitxer de configuració del servidor."),
        "wrong_secret": ("L’LMS i LAMB no tenen el mateix secret per a la clau «{key}».",
                         "Administrador de l’LMS: introdueix a l’eina LAMB el secret que et doni l’administrador de LAMB.",
                         "Administrador de LAMB: el secret és a Admin → LTI Settings. Si és correcte, comprova l’adreça pública de LAMB: darrere d’un servidor intermediari, LAMB ha de conèixer l’adreça a la qual crida l’LMS."),
        "creator_key": ("L’LMS ha enviat la clau «{key}». Cap organització d’aquest LAMB no la fa servir.",
                        "Administrador de l’LMS: introdueix a l’eina LAMB Creator la clau i el secret de la teva organització.",
                        "Administrador de l’organització: la clau i el secret de l’eina LAMB Creator són a la configuració de la teva organització a LAMB."),
        "creator_secret": ("L’LMS i LAMB no tenen el mateix secret per a la clau «{key}».",
                           "Administrador de l’LMS: introdueix a l’eina LAMB Creator el secret de la teva organització.",
                           "Administrador de l’organització: el secret de l’eina LAMB Creator és a la configuració de la teva organització a LAMB."),
        "not_configured": ("Aquest LAMB encara no té clau ni secret per a les activitats de l’LMS.", "",
                           "Administrador de LAMB: defineix-los a Admin → LTI Settings."),
        "stale_launch": ("Aquest llançament des de l’LMS ja s’havia fet servir o té més d’uns minuts, i LAMB no l’ha obert. Torna al curs i obre l’activitat de nou.",
                         "Administrador de l’LMS: si passa sempre, comprova que el rellotge del servidor de l’LMS va a l’hora.",
                         "Administrador de LAMB: un llançament s’accepta una sola vegada, dins del temps fixat a LTI_MAX_LAUNCH_AGE_SECONDS (deu minuts per defecte). Comprova el rellotge del servidor de LAMB."),
        "weak_secret": ("Aquest LAMB no obre activitats perquè el seu secret LTI no és segur: és un valor d’exemple, és igual que la clau o és massa curt.",
                        "Administrador de l’LMS: quan l’administrador de LAMB et doni un secret nou, introdueix-lo a l’eina LAMB.",
                        "Administrador de LAMB: defineix un secret nou d’almenys 16 caràcters a Admin → LTI Settings i dona’l a l’administrador de l’LMS."),
        "creator_weak_secret": ("Aquest LAMB no obre LAMB Creator per a la clau «{key}» perquè el secret d’aquesta organització no és segur: és un valor d’exemple, és igual que la clau o és massa curt.",
                                "Administrador de l’LMS: quan l’organització et doni un secret nou, introdueix-lo a l’eina LAMB Creator.",
                                "Administrador de l’organització: defineix un secret nou d’almenys 16 caràcters a la configuració de la teva organització a LAMB i dona’l a l’administrador de l’LMS."),
        "other_lms_name": ("Aquest LMS s’anomena «{key}» a LTI 1.3, i la seva organització a LAMB pertany a un LMS amb un altre nom.",
                "Administrador de l’LMS: digues a l’administrador de LAMB si és el mateix LMS. Moodle s’identifica amb la seva adreça o amb un identificador de lloc, i cada eina en pot fer servir un de diferent.",
                "Administrador de LAMB: si és el mateix LMS, escriu el nom que ja té l’organització a LMS installation, al registre LTI 1.3."),
        "unknown_organization": ('L’LMS ha demanat LAMB Creator a l’organització «{key}», que aquest LAMB no té o que aquest LMS no pot fer servir.',
                'Administrador de l’LMS: als paràmetres personalitzats de l’eina, escriu organization= seguit del nom curt de l’organització a LAMB.',
                'Administrador de LAMB: el nom curt és a la configuració de l’organització, i el registre LTI 1.3 d’aquest LMS ha d’incloure l’organització.'),
        "unknown_assistant": ('L’LMS ha demanat l’assistent publicat «{key}», que aquest LAMB no té o que aquest LMS no pot fer servir.',
                'Administrador de l’LMS: als paràmetres personalitzats de l’eina, escriu assistant= seguit de la clau LTI que es va mostrar en publicar l’assistent.',
                'Docent: comprova que l’assistent continua publicat. La seva organització ha de ser al registre LTI 1.3 d’aquest LMS.'),
        "unknown_entry": ('L’LMS ha demanat l’eina de LAMB «{key}», que no existeix.',
                'Administrador de l’LMS: el paràmetre personalitzat lamb_tool admet creator o assistant. Per a les activitats de LAMB, no el posis.',
                ''),
        "missing_user_id": ("L’LMS no ha dit qui ets (l’identificador d’usuari del llançament), i LAMB no et pot guardar les converses.",
                "Administrador de l’LMS: l’eina LAMB ha de rebre l’identificador de l’usuari. A LTI 1.1 és el camp user_id, que Moodle sempre envia; a LTI 1.3 el llançament no pot ser anònim.",
                "Administrador de LAMB: aquest llançament es rebutja expressament. Sense un identificador estable, un estudiant no podria tornar a trobar el seu historial."),
        "activity_unavailable": ("Aquesta activitat no està disponible. Torna al curs i consulta-ho amb el docent.", "", ""),
        "not_instructor": ('LAMB Creator només s’obre des de l’LMS per als docents, i el teu paper en aquest curs no és el de docent.',
                '',
                'Docent: obre l’enllaç amb el teu paper de docent al curs.'),
    },
    "eu": {
        "title": "LAMBek ezin izan du jarduera hau ireki",
        "anyone": "Irakaslea edo ikaslea bazara, erakutsi orri hau zure erakundean LMSa kudeatzen duen pertsonari.",
        "wrong_key": ("LMSak «{key}» gakoa bidali du. Ez da LAMB honek espero duen gakoa.",
                      "LMSaren administratzailea: ireki LAMB tresnaren ezarpenak LMSan eta sartu LAMBen administratzaileak ematen dizkizun gakoa eta sekretua.",
                      "LAMBen administratzailea: gakoa eta sekretua Admin → LTI Settings atalean daude. Han gordetzen denak zerbitzariaren konfigurazio-fitxategiko balioak ordezkatzen ditu."),
        "wrong_secret": ("LMSak eta LAMBek ez dute sekretu bera «{key}» gakoarentzat.",
                         "LMSaren administratzailea: sartu LAMB tresnan LAMBen administratzaileak ematen dizun sekretua.",
                         "LAMBen administratzailea: sekretua Admin → LTI Settings atalean dago. Zuzena bada, egiaztatu LAMBen helbide publikoa: proxy baten atzean, LAMBek jakin behar du LMSak zein helbidetara deitzen duen."),
        "creator_key": ("LMSak «{key}» gakoa bidali du. LAMB honetako erakunde batek ere ez du erabiltzen.",
                        "LMSaren administratzailea: sartu LAMB Creator tresnan zure erakundearen gakoa eta sekretua.",
                        "Erakundearen administratzailea: LAMB Creator tresnaren gakoa eta sekretua zure erakundearen ezarpenetan daude LAMBen."),
        "creator_secret": ("LMSak eta LAMBek ez dute sekretu bera «{key}» gakoarentzat.",
                           "LMSaren administratzailea: sartu LAMB Creator tresnan zure erakundearen sekretua.",
                           "Erakundearen administratzailea: LAMB Creator tresnaren sekretua zure erakundearen ezarpenetan dago LAMBen."),
        "not_configured": ("LAMB honek oraindik ez du gakorik eta sekreturik LMSko jardueretarako.", "",
                           "LAMBen administratzailea: ezarri Admin → LTI Settings atalean."),
        "stale_launch": ("LMSaren abiarazte hau lehendik erabilita zegoen edo minutu batzuk baino zaharragoa da, eta LAMBek ez du ireki. Itzuli ikastarora eta ireki jarduera berriro.",
                         "LMSaren administratzailea: beti gertatzen bada, egiaztatu LMS zerbitzariaren erlojua orduan dagoela.",
                         "LAMBen administratzailea: abiarazte bat behin bakarrik onartzen da, LTI_MAX_LAUNCH_AGE_SECONDS aldagaiak ezarritako denboraren barruan (hamar minutu, besterik ezean). Egiaztatu LAMB zerbitzariaren erlojua."),
        "weak_secret": ("LAMB honek ez du jarduerarik irekitzen, bere LTI sekretua ez delako segurua: adibide-balio bat da, gakoaren berdina da edo laburregia da.",
                        "LMSaren administratzailea: LAMBen administratzaileak sekretu berri bat ematen dizunean, sartu LAMB tresnan.",
                        "LAMBen administratzailea: ezarri gutxienez 16 karaktereko sekretu berri bat Admin → LTI Settings atalean, eta eman LMSaren administratzaileari."),
        "creator_weak_secret": ("LAMB honek ez du LAMB Creator irekitzen «{key}» gakoarentzat, erakunde horren sekretua ez delako segurua: adibide-balio bat da, gakoaren berdina da edo laburregia da.",
                                "LMSaren administratzailea: erakundeak sekretu berri bat ematen dizunean, sartu LAMB Creator tresnan.",
                                "Erakundearen administratzailea: ezarri gutxienez 16 karaktereko sekretu berri bat zure erakundearen ezarpenetan LAMBen, eta eman LMSaren administratzaileari."),
        "other_lms_name": ("LMS honek «{key}» izena erabiltzen du LTI 1.3n, eta LAMBen duen erakundea beste izen bateko LMS batena da.",
                "LMSaren administratzailea: esan LAMBen administratzaileari LMS bera den. Moodlek bere helbidea edo gune-identifikatzaile bat erabiltzen du izen gisa, eta tresna bakoitzak desberdina erabil dezake.",
                "LAMBen administratzailea: LMS bera bada, idatzi erakundeak lehendik duen izena LMS installation eremuan, LTI 1.3 erregistroan."),
        "unknown_organization": ('LMSak LAMB Creator eskatu du «{key}» erakundean, baina LAMB honek ez du erakunde hori, edo LMS honek ezin du erabili.',
                'LMSaren administratzailea: tresnaren parametro pertsonalizatuetan, idatzi organization= eta ondoren erakundearen izen laburra LAMBen.',
                'LAMBen administratzailea: izen laburra erakundearen ezarpenetan dago, eta LMS honen LTI 1.3 erregistroak erakundea izan behar du.'),
        "unknown_assistant": ('LMSak «{key}» laguntzaile argitaratua eskatu du, baina LAMB honek ez du, edo LMS honek ezin du erabili.',
                'LMSaren administratzailea: tresnaren parametro pertsonalizatuetan, idatzi assistant= eta ondoren laguntzailea argitaratzean erakutsi zen LTI gakoa.',
                'Irakaslea: egiaztatu laguntzailea argitaratuta dagoela oraindik. Bere erakundeak LMS honen LTI 1.3 erregistroan egon behar du.'),
        "unknown_entry": ('LMSak «{key}» LAMB tresna eskatu du, eta ez dago.',
                'LMSaren administratzailea: lamb_tool parametro pertsonalizatuak creator edo assistant onartzen ditu. LAMB jardueretarako, ez jarri.',
                ''),
        "missing_user_id": ("LMSak ez du esan nor zaren (abiaraztearen erabiltzaile-identifikatzailea), eta LAMBek ezin ditu zure elkarrizketak gorde.",
                "LMSko administratzailea: LAMB tresnak erabiltzailearen identifikatzailea jaso behar du. LTI 1.1en user_id eremua da, Moodlek beti bidaltzen duena; LTI 1.3n abiaraztea ezin da anonimoa izan.",
                "LAMBeko administratzailea: abiarazte hau nahita baztertzen da. Identifikatzaile egonkorrik gabe, ikasle batek ezin luke bere historia berriro aurkitu."),
        "activity_unavailable": ("Jarduera hau ez dago erabilgarri. Itzuli ikastarora eta galdetu irakasleari.", "", ""),
        "not_instructor": ('LAMB Creator LMStik irakasleentzat bakarrik irekitzen da, eta ikastaro honetan zure rola ez da irakaslearena.',
                '',
                'Irakaslea: ireki esteka ikastaroko irakasle-rolarekin.'),
    },
}


def supported_locale(value) -> str:
    """A supported base language, or no preference for an unsupported or missing tag."""
    if not isinstance(value, str):
        return ""
    code = value.strip().lower().replace("_", "-").split("-")[0]
    return code if code in TEXTS else ""


def language(request, post_data) -> str:
    """The language of the launch (`launch_presentation_locale`), else the browser's, else English."""
    wanted = [str((post_data or {}).get("launch_presentation_locale") or "")]
    wanted += [part.split(";")[0] for part in request.headers.get("accept-language", "").split(",")]
    for tag in wanted:
        code = supported_locale(tag)
        if code:
            return code
    return "en"


def page(request, post_data, problem: str, status_code: int, value: str = None):
    """The page for one of the problems in TEXTS, with the HTTP status the launch had before. `value` is what
    the launch named (a key, an organization, an assistant); by default the key of an LTI 1.1 launch."""
    code = language(request, post_data)
    what, lms, lamb = TEXTS[code][problem]
    key = str(value if value is not None else (post_data or {}).get("oauth_consumer_key") or "")[:80]
    return templates.TemplateResponse("lti_launch_problem.html", {
        "request": request, "lang": code, "title": TEXTS[code]["title"], "what": what.format(key=key),
        "steps": [line for line in (lms, lamb) if line], "anyone": TEXTS[code]["anyone"],
    }, status_code=status_code, headers={"Cache-Control": "no-store"})
