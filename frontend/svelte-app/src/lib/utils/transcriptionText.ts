const labels = {
    en: {
        title: 'Transcribe audio', subtitle: 'Turn a lecture, presentation or meeting into editable text.',
        loading: 'Loading services…', unavailable: 'No transcription service is available for this organization.',
        provider: 'Speech service', choose: 'Choose a service', destination: 'Audio will be sent to',
        privacy: 'Only send recordings you are allowed to share with this service. Its usage charges and retention rules apply. LAMB keeps no copy of the recording or transcript.',
        audio: 'Recording', language: 'Spoken language', auto: 'Detect automatically', submit: 'Send and transcribe',
        processing: 'Transcribing… Longer recordings can take several minutes.', waiting: 'Stop waiting',
        stopped: 'You stopped waiting. The service may still process and charge for this recording.',
        result: 'Transcript', hint: 'Check the text and download it before leaving this page.', download: 'Download text', copy: 'Copy',
        copied: 'Copied', copyError: 'Select the text and copy it manually.', reset: 'Clear and start again', retry: 'Reload services',
        invalid: 'Choose a supported recording format.', size: 'The recording is too large for this service.',
        empty: 'The service detected no speech.', busy: 'The service is busy. Try again later.',
        stale: 'The service changed. Reload and check the destination before sending.',
        timeout: 'The service timed out. Check whether it finished before retrying.',
        failure: 'Could not obtain a transcript. Check the recording and the selected service.'
    },
    ca: {
        title: 'Transcriu àudio', subtitle: 'Converteix una classe, una presentació o una reunió en text editable.',
        loading: 'S’estan carregant els serveis…', unavailable: 'Aquesta organització no té cap servei de transcripció disponible.',
        provider: 'Servei de transcripció', choose: 'Tria un servei', destination: 'L’àudio s’enviarà a',
        privacy: 'Envia només enregistraments que puguis compartir amb aquest servei. S’hi apliquen les seves tarifes i les seves condicions de conservació. LAMB no desa cap còpia de l’àudio ni de la transcripció.',
        audio: 'Enregistrament', language: 'Llengua de l’àudio', auto: 'Detecta-la automàticament', submit: 'Envia i transcriu',
        processing: 'S’està transcrivint… Els àudios llargs poden trigar uns minuts.', waiting: 'Deixa d’esperar',
        stopped: 'Has deixat d’esperar. El servei encara pot processar l’àudio i cobrar-te’n la transcripció.',
        result: 'Transcripció', hint: 'Revisa el text i descarrega’l abans de sortir de la pàgina.', download: 'Descarrega el text', copy: 'Copia',
        copied: 'Text copiat', copyError: 'Selecciona el text i copia’l manualment.', reset: 'Esborra-ho i torna a començar', retry: 'Torna a carregar els serveis',
        invalid: 'Tria un format d’àudio compatible.', size: 'L’enregistrament és massa gran per a aquest servei.',
        empty: 'El servei no ha detectat veu.', busy: 'El servei està ocupat. Torna-ho a provar més tard.',
        stale: 'El servei ha canviat. Torna a carregar els serveis i comprova la destinació abans d’enviar l’àudio.',
        timeout: 'S’ha esgotat el temps d’espera. Comprova si el servei ha acabat abans de repetir-ho.',
        failure: 'No s’ha pogut obtenir la transcripció. Comprova l’enregistrament i el servei triat.'
    },
    es: {
        title: 'Transcribir audio', subtitle: 'Convierte una clase, una presentación o una reunión en texto editable.',
        loading: 'Cargando servicios…', unavailable: 'Esta organización no tiene ningún servicio de transcripción disponible.',
        provider: 'Servicio de transcripción', choose: 'Elige un servicio', destination: 'El audio se enviará a',
        privacy: 'Envía solo grabaciones que puedas compartir con este servicio. Se aplican sus tarifas y condiciones de conservación. LAMB no guarda ninguna copia del audio ni de la transcripción.',
        audio: 'Grabación', language: 'Idioma del audio', auto: 'Detectar automáticamente', submit: 'Enviar y transcribir',
        processing: 'Transcribiendo… Las grabaciones largas pueden tardar varios minutos.', waiting: 'Dejar de esperar',
        stopped: 'Has dejado de esperar. El servicio aún puede procesar la grabación y cobrar por la transcripción.',
        result: 'Transcripción', hint: 'Revisa el texto y descárgalo antes de salir de la página.', download: 'Descargar texto', copy: 'Copiar',
        copied: 'Texto copiado', copyError: 'Selecciona el texto y cópialo manualmente.', reset: 'Borrar y volver a empezar', retry: 'Volver a cargar los servicios',
        invalid: 'Elige un formato de audio compatible.', size: 'La grabación es demasiado grande para este servicio.',
        empty: 'El servicio no ha detectado voz.', busy: 'El servicio está ocupado. Vuelve a intentarlo más tarde.',
        stale: 'El servicio ha cambiado. Vuelve a cargar los servicios y comprueba el destino antes del envío.',
        timeout: 'Se agotó el tiempo de espera. Comprueba si el servicio terminó antes de repetir el envío.',
        failure: 'No se pudo obtener la transcripción. Comprueba la grabación y el servicio seleccionado.'
    },
    eu: {
        title: 'Audioa transkribatu', subtitle: 'Bihurtu eskola, aurkezpen edo bilera baten audioa testu editagarri.',
        loading: 'Zerbitzuak kargatzen…', unavailable: 'Erakunde honek ez du transkripzio-zerbitzurik erabilgarri.',
        provider: 'Transkripzio-zerbitzua', choose: 'Aukeratu zerbitzu bat', destination: 'Audioa hona bidaliko da',
        privacy: 'Bidali zerbitzu honekin partekatzeko baimena dituzun grabazioak soilik. Zerbitzuaren tarifak eta datuak gordetzeko baldintzak aplikatuko dira. LAMBek ez du audioaren edo transkripzioaren kopiarik gordetzen.',
        audio: 'Grabazioa', language: 'Audioaren hizkuntza', auto: 'Detektatu automatikoki', submit: 'Bidali eta transkribatu',
        processing: 'Transkribatzen… Grabazio luzeek minutu batzuk har ditzakete.', waiting: 'Utzi itxaroteari',
        stopped: 'Itxaroteari utzi diozu. Zerbitzuak grabazioa prozesatu eta kobratu dezake oraindik.',
        result: 'Transkripzioa', hint: 'Berrikusi eta deskargatu testua orritik irten aurretik.', download: 'Deskargatu testua', copy: 'Kopiatu',
        copied: 'Kopiatuta', copyError: 'Hautatu testua eta kopiatu eskuz.', reset: 'Garbitu eta berriro hasi', retry: 'Kargatu zerbitzuak berriro',
        invalid: 'Aukeratu audio-formatu bateragarri bat.', size: 'Grabazioa handiegia da zerbitzu honetarako.',
        empty: 'Zerbitzuak ez du ahotsik detektatu.', busy: 'Zerbitzua lanpetuta dago. Saiatu geroago.',
        stale: 'Zerbitzua aldatu da. Kargatu berriro eta egiaztatu helmuga bidali aurretik.',
        timeout: 'Itxaronaldia agortu da. Egiaztatu zerbitzuak amaitu duen berriro saiatu aurretik.',
        failure: 'Ezin izan da transkripzioa lortu. Egiaztatu grabazioa eta aukeratutako zerbitzua.'
    }
};

export function transcriptionText(lang: string | null | undefined) {
    return labels[(lang || 'en').split('-')[0] as keyof typeof labels] || labels.en;
}
