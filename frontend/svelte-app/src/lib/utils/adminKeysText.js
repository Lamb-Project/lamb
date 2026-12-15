const text = {
	en: {title: 'Keys for applications', intro: 'A key lets an application call some of this organization’s published assistants through the OpenAI-compatible API. It names the assistants it opens and always expires.',
		label: 'Label', days: 'Expires after (days, 1 to 365)', opens: 'Opens', choose: 'Assistants this key opens', none: 'No published assistant in this organization.',
		create: 'Issue key', created: 'Copy this key now. It will not be shown again.', copy: 'Copy', copied: 'Copied', done: 'I have saved it',
		empty: 'No keys issued yet.', prefix: 'Key', status: 'Status', createdAt: 'Created', lastUsed: 'Last used', expiresAt: 'Expires',
		active: 'Active', revoked: 'Revoked', expired: 'Expired', never: 'Never', revoke: 'Revoke',
		confirmRevoke: 'Revoke this key? Applications using it will stop working.', error: 'The request failed. Try again.'},
	es: {title: 'Claves para aplicaciones', intro: 'Una clave permite a una aplicación llamar a algunos asistentes publicados de esta organización mediante la API compatible con OpenAI. Nombra los asistentes que abre y siempre caduca.',
		label: 'Etiqueta', days: 'Caduca a los (días, de 1 a 365)', opens: 'Abre', choose: 'Asistentes que abre esta clave', none: 'No hay ningún asistente publicado en esta organización.',
		create: 'Emitir clave', created: 'Copia esta clave ahora. No se volverá a mostrar.', copy: 'Copiar', copied: 'Copiada', done: 'Ya la he guardado',
		empty: 'Todavía no se ha emitido ninguna clave.', prefix: 'Clave', status: 'Estado', createdAt: 'Creada', lastUsed: 'Último uso', expiresAt: 'Caduca',
		active: 'Activa', revoked: 'Revocada', expired: 'Caducada', never: 'Nunca', revoke: 'Revocar',
		confirmRevoke: '¿Revocar esta clave? Las aplicaciones que la usan dejarán de funcionar.', error: 'La petición ha fallado. Inténtalo de nuevo.'},
	ca: {title: 'Claus per a aplicacions', intro: 'Una clau permet a una aplicació cridar alguns assistents publicats d’aquesta organització mitjançant l’API compatible amb OpenAI. Anomena els assistents que obre i sempre caduca.',
		label: 'Etiqueta', days: 'Caduca al cap de (dies, d’1 a 365)', opens: 'Obre', choose: 'Assistents que obre aquesta clau', none: 'No hi ha cap assistent publicat en aquesta organització.',
		create: 'Emet la clau', created: 'Copia aquesta clau ara. No es tornarà a mostrar.', copy: 'Copia', copied: 'Copiada', done: 'Ja l’he desada',
		empty: 'Encara no s’ha emès cap clau.', prefix: 'Clau', status: 'Estat', createdAt: 'Creada', lastUsed: 'Darrer ús', expiresAt: 'Caduca',
		active: 'Activa', revoked: 'Revocada', expired: 'Caducada', never: 'Mai', revoke: 'Revoca',
		confirmRevoke: 'Vols revocar aquesta clau? Les aplicacions que la fan servir deixaran de funcionar.', error: 'La petició ha fallat. Torna-ho a provar.'},
	eu: {title: 'Aplikazioetarako gakoak', intro: 'Gako batek aukera ematen dio aplikazio bati erakunde honen laguntzaile argitaratu batzuei deitzeko, OpenAIrekin bateragarria den APIaren bidez. Irekitzen dituen laguntzaileak izendatzen ditu eta beti iraungitzen da.',
		label: 'Etiketa', days: 'Iraungitzea (egunak, 1etik 365era)', opens: 'Irekitzen du', choose: 'Gako honek irekitzen dituen laguntzaileak', none: 'Ez dago laguntzaile argitaraturik erakunde honetan.',
		create: 'Eman gakoa', created: 'Kopiatu gako hau orain. Ez da berriro erakutsiko.', copy: 'Kopiatu', copied: 'Kopiatuta', done: 'Gorde dut',
		empty: 'Oraindik ez da gakorik eman.', prefix: 'Gakoa', status: 'Egoera', createdAt: 'Sortua', lastUsed: 'Azken erabilera', expiresAt: 'Iraungitzea',
		active: 'Aktiboa', revoked: 'Baliogabetua', expired: 'Iraungia', never: 'Inoiz ez', revoke: 'Baliogabetu',
		confirmRevoke: 'Gako hau baliogabetu? Hura erabiltzen duten aplikazioek funtzionatzeari utziko diote.', error: 'Eskaerak huts egin du. Saiatu berriro.'},
};
/** @param {string | null | undefined} language */
export function adminKeysText(language) {
    const code = language?.split('-')[0];
    return code === 'es' || code === 'ca' || code === 'eu' ? text[code] : text.en;
}
