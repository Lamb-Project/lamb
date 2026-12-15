const text = {
    en: {connection:'Connection', charts:'Charts', open:'Open in Moodle · Charts', list:'Saved charts', empty:'No saved charts are available for this connection.', select:'Select a saved chart', ask:'Ask AAC about this chart', busy:'Finish or stop the current AAC turn first.', more:'Load more', reload:'Reload list', back:'Back to charts', snapshot:'Saved snapshot, not live Moodle data. Refreshing is a separate request and creates a new snapshot.', caption:'Submission counts, not learning. Outstanding includes drafts.'},
    es: {connection:'Conexión', charts:'Gráficos', open:'Abrir en Moodle · Gráficos', list:'Gráficos guardados', empty:'No hay gráficos guardados disponibles para esta conexión.', select:'Selecciona un gráfico guardado', ask:'Preguntar a AAC sobre este gráfico', busy:'Termina o detén primero el turno actual de AAC.', more:'Cargar más', reload:'Recargar lista', back:'Volver a los gráficos', snapshot:'Datos guardados, no datos actuales de Moodle. Actualizar requiere otra petición y crea una nueva captura.', caption:'Recuentos de entregas, no de aprendizaje. Las pendientes incluyen borradores.'},
    ca: {connection:'Connexió', charts:'Gràfics', open:'Obre a Moodle · Gràfics', list:'Gràfics desats', empty:'No hi ha gràfics desats disponibles per a aquesta connexió.', select:'Selecciona un gràfic desat', ask:'Pregunta a AAC sobre aquest gràfic', busy:'Acaba o atura primer el torn actual d’AAC.', more:'Carrega’n més', reload:'Recarrega la llista', back:'Torna als gràfics', snapshot:'Dades desades, no dades actuals de Moodle. Actualitzar requereix una altra petició i crea una nova captura.', caption:'Recomptes de lliuraments, no d’aprenentatge. Els pendents inclouen esborranys.'},
    eu: {connection:'Konexioa', charts:'Grafikoak', open:'Ireki Moodle · Grafikoak atalean', list:'Gordetako grafikoak', empty:'Ez dago konexio honetarako gordetako grafikorik erabilgarri.', select:'Hautatu gordetako grafiko bat', ask:'Galdetu AACri grafiko honi buruz', busy:'Amaitu edo gelditu AACren uneko txanda lehenik.', more:'Kargatu gehiago', reload:'Birkargatu zerrenda', back:'Itzuli grafikoetara', snapshot:'Gordetako datuak dira, ez Moodleko zuzeneko datuak. Eguneratzeak beste eskaera bat behar du eta datu-kopia berri bat sortzen du.', caption:'Entrega kopuruak, ez ikaskuntza. Zain daudenek zirriborroak barne hartzen dituzte.'}
};
const deletion = {
    en: {remove:'Delete chart', cancel:'Cancel', question:'Delete this saved chart?', removed:'This saved chart was deleted.',
        warning:'This permanently removes the snapshot from LAMB. The conversation and Moodle stay unchanged.',
        failed:'Could not confirm deletion. Reload the chart list before retrying.', removing:'Deleting…'},
    es: {remove:'Eliminar gráfico', cancel:'Cancelar', question:'¿Eliminar este gráfico guardado?', removed:'Se eliminó este gráfico guardado.',
        warning:'Se eliminará esta captura de LAMB de forma permanente. La conversación y Moodle se conservarán sin cambios.',
        failed:'No se pudo confirmar la eliminación. Vuelve a cargar la lista antes de repetirla.', removing:'Eliminando…'},
    ca: {remove:'Suprimeix el gràfic', cancel:'Cancel·la', question:'Vols suprimir aquest gràfic desat?', removed:'Aquest gràfic desat s’ha suprimit.',
        warning:'Se suprimirà la captura de LAMB de manera permanent. La conversa i Moodle quedaran intactes.',
        failed:'No s’ha pogut confirmar la supressió. Torna a carregar la llista abans de repetir-ho.', removing:'S’està suprimint…'},
    eu: {remove:'Ezabatu grafikoa', cancel:'Utzi', question:'Gordetako grafiko hau ezabatu nahi duzu?', removed:'Gordetako grafiko hau ezabatu egin da.',
        warning:'Gordetako kopia behin betiko ezabatuko da LAMBetik. Elkarrizketa eta Moodle ez dira aldatuko.',
        failed:'Ezin izan da ezabatzea baieztatu. Kargatu berriro zerrenda saiatu aurretik.', removing:'Ezabatzen…'}
};
/** @param {string | null | undefined} language */
export function workspaceText(language) {
    const key = language === 'ca' || language === 'es' || language === 'eu' ? language : 'en';
    return {...text[key], ...deletion[key]};
}
