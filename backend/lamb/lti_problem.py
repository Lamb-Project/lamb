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
        "unknown_organization": ('The LMS asked for LAMB Creator in the organization “{key}”, which this LAMB does not have or which this LMS may not use.',
                'LMS administrator: in the custom parameters of the tool, write organization= followed by the short name of the organization in LAMB.',
                "LAMB administrator: the short name is in the organization's settings, and the LTI 1.3 registration of this LMS must list the organization."),
        "unknown_assistant": ('The LMS asked for the published assistant “{key}”, which this LAMB does not have or which this LMS may not use.',
                'LMS administrator: in the custom parameters of the tool, write assistant= followed by the LTI key shown when the assistant was published.',
                'Teacher: check that the assistant is still published. Its organization must be listed in the LTI 1.3 registration of this LMS.'),
        "unknown_entry": ('The LMS asked for the LAMB tool “{key}”, which does not exist.',
                'LMS administrator: the custom parameter lamb_tool takes creator or assistant. Leave it out for LAMB activities.',
                ''),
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
        "unknown_organization": ('El LMS ha pedido LAMB Creator en la organización «{key}», que este LAMB no tiene o que este LMS no puede usar.',
                'Administrador del LMS: en los parámetros personalizados de la herramienta, escribe organization= seguido del nombre corto de la organización en LAMB.',
                'Administrador de LAMB: el nombre corto está en los ajustes de la organización, y el registro LTI 1.3 de este LMS debe incluir la organización.'),
        "unknown_assistant": ('El LMS ha pedido el asistente publicado «{key}», que este LAMB no tiene o que este LMS no puede usar.',
                'Administrador del LMS: en los parámetros personalizados de la herramienta, escribe assistant= seguido de la clave LTI que se mostró al publicar el asistente.',
                'Docente: comprueba que el asistente sigue publicado. Su organización debe estar incluida en el registro LTI 1.3 de este LMS.'),
        "unknown_entry": ('El LMS ha pedido la herramienta de LAMB «{key}», que no existe.',
                'Administrador del LMS: el parámetro personalizado lamb_tool admite creator o assistant. Para las actividades de LAMB, no lo pongas.',
                ''),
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
        "unknown_organization": ('L’LMS ha demanat LAMB Creator a l’organització «{key}», que aquest LAMB no té o que aquest LMS no pot fer servir.',
                'Administrador de l’LMS: als paràmetres personalitzats de l’eina, escriu organization= seguit del nom curt de l’organització a LAMB.',
                'Administrador de LAMB: el nom curt és a la configuració de l’organització, i el registre LTI 1.3 d’aquest LMS ha d’incloure l’organització.'),
        "unknown_assistant": ('L’LMS ha demanat l’assistent publicat «{key}», que aquest LAMB no té o que aquest LMS no pot fer servir.',
                'Administrador de l’LMS: als paràmetres personalitzats de l’eina, escriu assistant= seguit de la clau LTI que es va mostrar en publicar l’assistent.',
                'Docent: comprova que l’assistent continua publicat. La seva organització ha de ser al registre LTI 1.3 d’aquest LMS.'),
        "unknown_entry": ('L’LMS ha demanat l’eina de LAMB «{key}», que no existeix.',
                'Administrador de l’LMS: el paràmetre personalitzat lamb_tool admet creator o assistant. Per a les activitats de LAMB, no el posis.',
                ''),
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
        "unknown_organization": ('LMSak LAMB Creator eskatu du «{key}» erakundean, baina LAMB honek ez du erakunde hori, edo LMS honek ezin du erabili.',
                'LMSaren administratzailea: tresnaren parametro pertsonalizatuetan, idatzi organization= eta ondoren erakundearen izen laburra LAMBen.',
                'LAMBen administratzailea: izen laburra erakundearen ezarpenetan dago, eta LMS honen LTI 1.3 erregistroak erakundea izan behar du.'),
        "unknown_assistant": ('LMSak «{key}» laguntzaile argitaratua eskatu du, baina LAMB honek ez du, edo LMS honek ezin du erabili.',
                'LMSaren administratzailea: tresnaren parametro pertsonalizatuetan, idatzi assistant= eta ondoren laguntzailea argitaratzean erakutsi zen LTI gakoa.',
                'Irakaslea: egiaztatu laguntzailea argitaratuta dagoela oraindik. Bere erakundeak LMS honen LTI 1.3 erregistroan egon behar du.'),
        "unknown_entry": ('LMSak «{key}» LAMB tresna eskatu du, eta ez dago.',
                'LMSaren administratzailea: lamb_tool parametro pertsonalizatuak creator edo assistant onartzen ditu. LAMB jardueretarako, ez jarri.',
                ''),
        "not_instructor": ('LAMB Creator LMStik irakasleentzat bakarrik irekitzen da, eta ikastaro honetan zure rola ez da irakaslearena.',
                '',
                'Irakaslea: ireki esteka ikastaroko irakasle-rolarekin.'),
    },
}


def language(request, post_data) -> str:
    """The language of the launch (`launch_presentation_locale`), else the browser's, else English."""
    wanted = [str((post_data or {}).get("launch_presentation_locale") or "")]
    wanted += [part.split(";")[0] for part in request.headers.get("accept-language", "").split(",")]
    for tag in wanted:
        code = tag.strip().lower().replace("_", "-").split("-")[0]
        if code in TEXTS:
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
