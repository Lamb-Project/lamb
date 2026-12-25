"""Human-readable import approval. Detailed hashes stay in the stored review."""
LABELS = {
    'en': {
        'src': 'Source',
        'course': 'Course / activity',
        'dest': 'Destination',
        'library': 'Library',
        'size': 'Converted size',
        'media': 'Images / media omitted',
        'other': 'Other conversion warnings',
        'hidden': 'Hidden chapters skipped',
        'refresh': 'This adds the current version. The earlier document stays in the Library.',
        'new': 'LAMB creates this Library before it imports the documents.',
        'notice': 'Text conversion preserves headings, lists, links and simple tables.\nImages and media (including image-based formulae) are omitted. No OCR.',
        'next': 'No Knowledge Base uses these documents until you add them to one.',
    },
    'es': {
        'src': 'Fuente',
        'course': 'Curso / actividad',
        'dest': 'Destino',
        'library': 'Biblioteca',
        'size': 'Tamaño convertido',
        'media': 'Imágenes / medios omitidos',
        'other': 'Otras advertencias de conversión',
        'hidden': 'Capítulos ocultos omitidos',
        'refresh': 'Añade la versión actual. El documento anterior sigue en la biblioteca.',
        'new': 'LAMB crea esta biblioteca antes de importar los documentos.',
        'notice': 'La conversión conserva títulos, listas, enlaces y tablas sencillas.\nOmite imágenes y medios, incluidas fórmulas en imagen. Sin OCR.',
        'next': 'Ninguna base de conocimiento usa estos documentos hasta que los añadas a una.',
    },
    'ca': {
        'src': 'Font',
        'course': 'Curs / activitat',
        'dest': 'Destinació',
        'library': 'Biblioteca',
        'size': 'Mida convertida',
        'media': 'Imatges / mitjans omesos',
        'other': 'Altres advertiments de conversió',
        'hidden': 'Capítols ocults omesos',
        'refresh': 'Afegeix la versió actual. El document anterior continua a la biblioteca.',
        'new': 'LAMB crea aquesta biblioteca abans d’importar els documents.',
        'notice': 'La conversió conserva títols, llistes, enllaços i taules senzilles.\nOmet imatges i mitjans, incloses fórmules en imatge. Sense OCR.',
        'next': 'Cap base de coneixement fa servir aquests documents fins que els afegeixis a una.',
    },
    'eu': {
        'src': 'Iturria',
        'course': 'Ikastaroa / jarduera',
        'dest': 'Helmuga',
        'library': 'Liburutegia',
        'size': 'Bihurtutako tamaina',
        'media': 'Baztertutako irudiak / multimedia',
        'other': 'Bihurketaren beste ohar batzuk',
        'hidden': 'Baztertutako ezkutuko kapituluak',
        'refresh': 'Uneko bertsioa gehitzen du. Aurreko dokumentua liburutegian geratzen da.',
        'new': 'LAMBek liburutegi hau sortzen du dokumentuak inportatu aurretik.',
        'notice': 'Bihurketak izenburuak, zerrendak, estekak eta taula sinpleak mantentzen ditu.\nIrudiak eta multimedia baztertzen ditu, baita irudietako formulak ere. OCRrik gabe.',
        'next': 'Ezagutza-base batek ere ez ditu dokumentu hauek erabiltzen, batera gehitu arte.',
    },
}


COURSE_WORDS = {
    'en': ('Documents to import from course', 'Skipped', 'One approval covers exactly these documents. Skipped items are not imported.',
           {'not_a_document': 'not a document', 'hidden': 'hidden in Moodle', 'not_in_course': 'not in this course',
            'unsupported_format': 'unsupported format', 'over_10_MiB': 'over 10 MiB', 'external_repository_file': 'external repository link',
            'no_files': 'no files', 'not_importable': 'not importable'}),
    'es': ('Documentos para importar del curso', 'Omitidos', 'Una aprobación cubre exactamente estos documentos. Los omitidos no se importan.',
           {'not_a_document': 'no es un documento', 'hidden': 'oculto en Moodle', 'not_in_course': 'no está en este curso',
            'unsupported_format': 'formato no compatible', 'over_10_MiB': 'supera 10 MiB', 'external_repository_file': 'enlace a repositorio externo',
            'no_files': 'sin archivos', 'not_importable': 'no importable'}),
    'ca': ('Documents per importar del curs', 'Omesos', 'Una aprovació cobreix exactament aquests documents. Els omesos no s’importen.',
           {'not_a_document': 'no és un document', 'hidden': 'ocult a Moodle', 'not_in_course': 'no és en aquest curs',
            'unsupported_format': 'format no compatible', 'over_10_MiB': 'supera 10 MiB', 'external_repository_file': 'enllaç a un repositori extern',
            'no_files': 'sense fitxers', 'not_importable': 'no importable'}),
    'eu': ('Ikastarotik inportatzeko dokumentuak', 'Baztertuak', 'Onarpen bakarrak dokumentu hauek hartzen ditu. Baztertuak ez dira inportatzen.',
           {'not_a_document': 'ez da dokumentua', 'hidden': 'Moodlen ezkutatua', 'not_in_course': 'ez dago ikastaro honetan',
            'unsupported_format': 'formatu onartugabea', 'over_10_MiB': '10 MiB baino gehiago', 'external_repository_file': 'kanpoko biltegirako esteka',
            'no_files': 'fitxategirik ez', 'not_importable': 'ezin da inportatu'}),
}


def course_item_label(item, locations, language):
    """Keep Moodle names on one line and retain the precise path used by the importer."""
    def clean(value):
        return " ".join(str(value or "").splitlines()).strip()

    source = item.get('source') or {}
    module = source.get('module_id')
    location = locations.get(str(module), {})
    path = clean(item['path'])
    title = clean(location.get('module'))
    prefix = [clean(location.get(key)) for key in ('parent', 'section')]
    if title and title != path and not path.startswith(title + '/'):
        prefix.append(title)
    label = ' / '.join(part for part in prefix if part)
    if label:
        label += ' / ' if not path.startswith('/') else ' '
    label += path
    kind = source.get('kind')
    if kind in {'page', 'book'}:
        titles = {'en': ('Moodle page', 'Moodle book'), 'es': ('Página de Moodle', 'Libro de Moodle'),
                  'ca': ('Pàgina de Moodle', 'Llibre de Moodle'), 'eu': ('Moodleko orria', 'Moodleko liburua')}
        page, book = titles.get(language, titles['en'])
        document_type = book if kind == 'book' else page
        if item.get('filename'):
            label += ' (' + clean(item['filename']) + ')'
    else:
        filename = path.rsplit('/', 1)[-1]
        document_type = filename.rsplit('.', 1)[-1].upper() if '.' in filename else ''
    details = [f"#{module}" if module else '', document_type]
    if any(details):
        label += ' [' + ', '.join(part for part in details if part) + ']'
    return label


def _losses(file, l):
    losses = file.get('conversion_losses') or {}
    media = losses.get('images', 0) + losses.get('media', 0)
    return f"{l['media']}: {media}; {l['other']}: {sum(losses.values()) - media}"


def _destination(review, l):
    dest = review['destination']
    lines = [f"{l['dest']}: {l['library']} {dest.get('new_library') or dest.get('name') or dest['library_id']}"]
    return lines + [l['new']] if dest.get('new_library') else lines


def render_course_batch(review, language):
    """Documents chosen across a course (#524): every document and every skip, before approval."""
    l = LABELS.get(language, LABELS['en'])
    w = COURSE_WORDS.get(language, COURSE_WORDS['en'])
    lines = [f"{w[0]} {review['source']['course_id']}: {review['file_count']} ({review['bytes']} bytes)", *_destination(review, l)]
    for file in review['files']:
        label = course_item_label(file, review.get('locations', {}), language)
        lines.append(f"- {label} ({file['bytes']} bytes; {_losses(file, l)})")
    if review.get('skipped'):
        lines.append(f"{w[1]}: {len(review['skipped'])}")
        for item in review['skipped']:
            label = item.get('path') or item.get('name') or f"#{item.get('module_id')}"
            lines.append(f"- {label}: {w[3].get(item['reason'], item['reason'])}")
    return '\n'.join([*lines, l['notice'], w[2], l['next']])


FOLDER_WORDS = {
    'en': ('Files to import', 'Skipped files', 'One approval covers the listed files, including subfolders.', 'excluded by you'),
    'es': ('Archivos para importar', 'Archivos excluidos', 'Una aprobación cubre los archivos indicados, incluidas las subcarpetas.', 'excluido por ti'),
    'ca': ('Fitxers per importar', 'Fitxers exclosos', 'Una aprovació cobreix els fitxers indicats, incloses les subcarpetes.', 'exclòs per tu'),
    'eu': ('Inportatzeko fitxategiak', 'Baztertutako fitxategiak', 'Onarpen bakarrak zerrendatutako fitxategiak hartzen ditu, azpikarpetak barne.', 'zuk baztertua'),
}


def render_review(review, language):
    if review.get('kind') == 'course':
        return render_course_batch(review, language)
    l = LABELS.get(language, LABELS['en'])
    source = review['source']
    lines = [f"{l['src']}: {source['title']}", source['source_url'],
             f"{l['course']}: {source['course_id']} / {source['module_id']}", *_destination(review, l)]
    if review.get('kind') == 'folder':
        words = FOLDER_WORDS.get(language, FOLDER_WORDS['en'])
        reasons = dict(COURSE_WORDS.get(language, COURSE_WORDS['en'])[3], excluded_by_user=words[3])
        lines += [f"{words[0]}: {review['file_count']}", f"{l['size']}: {review['bytes']} bytes"]
        lines += [f"- {file['path']} ({file['bytes']} bytes; {_losses(file, l)})" for file in review['files']]
        lines.append(f"{words[1]}: {len(review['skipped'])}")
        lines += [f"- {file['path']}: {reasons.get(file['reason'], file['reason'])}" for file in review['skipped']]
        return '\n'.join([*lines, l['notice'], words[2], l['next']])
    if review.get('refresh_of'):
        lines.append(l['refresh'])
    lines += [f"{l['size']}: {review['bytes']} bytes", _losses(review, l)]
    if review.get('hidden_chapters_skipped'):
        lines.append(f"{l['hidden']}: {review['hidden_chapters_skipped']}")
    return '\n'.join([*lines, l['notice'], l['next']])
