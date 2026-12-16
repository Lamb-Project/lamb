"""Human-readable import approval. Detailed hashes stay in the stored review."""
LABELS = {
    'en': ('Source', 'Course / activity', 'Destination', 'single-file grounding', 'Knowledge base',
           'Converted size', 'characters', 'estimated tokens', 'Images / media omitted', 'Other conversion warnings',
           'Hidden chapters skipped', 'Replaces the previous imported version',
           'Text conversion preserves headings, lists, links and simple tables.\nImages and media (including image-based formulae) are omitted. No OCR.',
           'The assistant model needs room for the document, instructions and conversation.\nTokens are estimated from UTF-8 bytes / 3, not the model tokenizer.',
           'LARGE DOCUMENT: a knowledge base is recommended.\nApprove only if you explicitly want the entire document as single-file grounding.'),
    'es': ('Fuente', 'Curso / actividad', 'Destino', 'documento de contexto de archivo único', 'Base de conocimiento',
           'Tamaño convertido', 'caracteres', 'tokens estimados', 'Imágenes / medios omitidos', 'Otras advertencias de conversión',
           'Capítulos ocultos omitidos', 'Sustituye la versión importada anterior',
           'La conversión conserva títulos, listas, enlaces y tablas sencillas.\nOmite imágenes y medios, incluidas fórmulas en imagen. Sin OCR.',
           'El modelo del asistente necesita espacio para el documento, las instrucciones y la conversación.\nLos tokens se estiman con los bytes UTF-8 / 3, sin el tokenizador del modelo.',
           'DOCUMENTO GRANDE: se recomienda una base de conocimiento.\nAprueba solo si quieres expresamente el documento completo como contexto de archivo único.'),
    'ca': ('Font', 'Curs / activitat', 'Destinació', 'document de context d’un sol fitxer', 'Base de coneixement',
           'Mida convertida', 'caràcters', 'tokens estimats', 'Imatges / mitjans omesos', 'Altres advertiments de conversió',
           'Capítols ocults omesos', 'Substitueix la versió importada anterior',
           'La conversió conserva títols, llistes, enllaços i taules senzilles.\nOmet imatges i mitjans, incloses fórmules en imatge. Sense OCR.',
           'El model de l’assistent necessita espai per al document, les instruccions i la conversa.\nEls tokens s’estimen amb els bytes UTF-8 / 3, sense el tokenitzador del model.',
           'DOCUMENT GRAN: es recomana una base de coneixement.\nAprova només si vols expressament el document complet com a context d’un sol fitxer.'),
    'eu': ('Iturria', 'Ikastaroa / jarduera', 'Helmuga', 'fitxategi bakarreko testuingurua', 'Ezagutza-basea',
           'Bihurtutako tamaina', 'karaktere', 'zenbatetsitako tokenak', 'Baztertutako irudiak / multimedia', 'Bihurketaren beste ohar batzuk',
           'Baztertutako ezkutuko kapituluak', 'Aurretik inportatutako bertsioa ordezten du',
           'Bihurketak izenburuak, zerrendak, estekak eta taula sinpleak mantentzen ditu.\nIrudiak eta multimedia baztertzen ditu, baita irudietako formulak ere. OCRrik gabe.',
           'Laguntzailearen ereduak dokumenturako, jarraibideetarako eta elkarrizketarako lekua behar du.\nTokenak UTF-8 byteak / 3 erabiliz zenbatesten dira, ereduaren tokenizatzailea erabili gabe.',
           'DOKUMENTU HANDIA: ezagutza-basea gomendatzen da.\nOnartu soilik dokumentu osoa fitxategi bakarreko testuinguru gisa nahi baduzu.'),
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


def render_course_batch(review, language, advanced, chunking):
    """Documents chosen across a course (#524): every document and every skip, before approval."""
    l = LABELS.get(language, LABELS['en'])
    w = COURSE_WORDS.get(language, COURSE_WORDS['en'])
    dest = review['destination']
    lines = [f"{w[0]} {review['source']['course_id']}: {review['file_count']} ({review['bytes']} bytes)",
             f"{l[2]}: {l[4]} {dest.get('new_kb') or dest['kb_id']}"]
    if dest.get('new_kb'):
        lines.append({'en': 'A new knowledge base will be created before importing these files.',
                      'es': 'Se creará una base de conocimiento nueva antes de importar estos archivos.',
                      'ca': 'Es crearà una base de coneixement nova abans d’importar aquests fitxers.',
                      'eu': 'Ezagutza-base berria sortuko da fitxategiak inportatu aurretik.'}.get(language, 'A new knowledge base will be created before importing these files.'))
    if review.get('files') and chunking(review['files'][0]):
        lines.append(chunking(review['files'][0]))
    for file in review['files']:
        losses = file.get('conversion_losses', {})
        label = course_item_label(file, review.get('locations', {}), language)
        lines.append(f"- {label} ({file['bytes']} bytes; {l[8]}: {losses.get('images', 0) + losses.get('media', 0)})")
    if review.get('skipped'):
        lines.append(f"{w[1]}: {len(review['skipped'])}")
        for item in review['skipped']:
            label = item.get('path') or item.get('name') or f"#{item.get('module_id')}"
            lines.append(f"- {label}: {w[3].get(item['reason'], item['reason'])}")
    return '\n'.join(lines + [l[12], w[2]])


def render_review(review, language, advanced=True):
    text = _render_review(review, language, advanced)
    counts = review.get('workload')
    if not counts:
        return text
    labels = {
        'es': ('Trabajos de indexación', 'Fragmentos', 'Bytes convertidos', 'Bytes con solapamiento'),
        'ca': ('Tasques d’indexació', 'Fragments', 'Bytes convertits', 'Bytes amb solapament'),
        'eu': ('Indexatze-lanak', 'Zatiak', 'Bihurtutako byteak', 'Gainjartzea barne duten byteak'),
    }.get(language, ('Ingestion jobs', 'Passages', 'Converted bytes', 'Bytes including overlap'))
    values = ('jobs', 'passages', 'converted_bytes', 'embedding_bytes')
    return text + '\n' + ' · '.join(f'{label} {counts[key]}' for label, key in zip(labels, values))


def _render_review(review, language, advanced):
    l = LABELS.get(language, LABELS['en'])
    if review.get('kind') == 'course':
        def chunking(item):
            config = item.get('ingestion')
            if not config: return ''
            words = {'en': ('Chunk size', 'overlap', 'characters', 'tokens'),
                     'es': ('Tamaño de fragmento', 'solapamiento', 'caracteres', 'tokens'),
                     'ca': ('Mida del fragment', 'solapament', 'caràcters', 'tokens'),
                     'eu': ('Zatiaren tamaina', 'gainjartzea', 'karaktere', 'token')}.get(language) or ('Chunk size', 'overlap', 'characters', 'tokens')
            units = words[3] if config['units'] == 'tokens' else words[2]
            return f"{words[0]}: {config['chunk_size']} {units}; {words[1]}: {config['chunk_overlap']} {units}."
        return render_course_batch(review, language, advanced, chunking)
    source, dest = review['source'], review['destination']
    loss = review.get('conversion_losses', {})
    lines = [f"{l[0]}: {source['title']}", source['source_url'],
             f"{l[1]}: {source['course_id']} / {source['module_id']}",
             f"{l[2]}: {l[3] if dest['single_file'] else l[4] + ' ' + str(dest.get('new_kb') or dest['kb_id'])}"]
    if dest.get('new_kb'):
        lines.append({'en': 'A new knowledge base will be created before importing these files.',
                      'es': 'Se creará una base de conocimiento nueva antes de importar estos archivos.',
                      'ca': 'Es crearà una base de coneixement nova abans d’importar aquests fitxers.',
                      'eu': 'Ezagutza-base berria sortuko da fitxategiak inportatu aurretik.'}.get(language, 'A new knowledge base will be created before importing these files.'))
    def chunking(item):
        config = item.get('ingestion')
        if not config: return ''
        words = {'en': ('Chunk size', 'overlap', 'characters', 'tokens'),
                 'es': ('Tamaño de fragmento', 'solapamiento', 'caracteres', 'tokens'),
                 'ca': ('Mida del fragment', 'solapament', 'caràcters', 'tokens'),
                 'eu': ('Zatiaren tamaina', 'gainjartzea', 'karaktere', 'token')}.get(language)
        words = words or ('Chunk size', 'overlap', 'characters', 'tokens')
        units = words[3] if config['units'] == 'tokens' else words[2]
        text = f"{words[0]}: {config['chunk_size']} {units}; {words[1]}: {config['chunk_overlap']} {units}."
        return text + (f" {config['splitter_type']} ({config['plugin_name']})" if advanced else '')
    if chunking(review): lines.append(chunking(review))
    if review.get('kind') == 'folder':
        words = {
            'en': ('Files to import', 'Skipped files', 'One approval covers the listed files, including subfolders.'),
            'es': ('Archivos para importar', 'Archivos excluidos', 'Una aprobación cubre los archivos indicados, incluidas las subcarpetas.'),
            'ca': ('Fitxers per importar', 'Fitxers exclosos', 'Una aprovació cobreix els fitxers indicats, incloses les subcarpetes.'),
            'eu': ('Inportatzeko fitxategiak', 'Baztertutako fitxategiak', 'Onarpen bakarrak zerrendatutako fitxategiak hartzen ditu, azpikarpetak barne.'),
        }.get(language, ('Files to import', 'Skipped files', 'One approval covers the listed files, including subfolders.'))
        lines += [f"{words[0]}: {review['file_count']}", f"{l[5]}: {review['bytes']} bytes"]
        for file in review['files']:
            losses = file['conversion_losses']
            lines.append(f"- {file['path']} ({file['bytes']} bytes; {l[8]}: {losses.get('images', 0) + losses.get('media', 0)}; {l[9]}: {sum(v for k, v in losses.items() if k not in {'images', 'media'})})")
            if chunking(file): lines.append('  ' + chunking(file))
        lines.append(f"{words[1]}: {len(review['skipped'])}")
        reasons = dict(zip(('excluded_by_user', 'unsupported_format', 'external_repository_file', 'over_10_MiB'), {
            'en': ('excluded by you', 'unsupported format', 'external repository link', 'over 10 MiB'),
            'es': ('excluido por ti', 'formato no compatible', 'enlace a repositorio externo', 'supera 10 MiB'),
            'ca': ('exclòs per tu', 'format no compatible', 'enllaç a un repositori extern', 'supera 10 MiB'),
            'eu': ('zuk baztertua', 'formatu onartugabea', 'kanpoko biltegirako esteka', '10 MiB baino gehiago'),
        }.get(language, ('excluded by you', 'unsupported format', 'external repository link', 'over 10 MiB'))))
        lines += [f"- {file['path']}: {reasons.get(file['reason'], file['reason'])}" for file in review['skipped']]
        return '\n'.join(lines + [l[12], words[2]])
    if review.get('replacement_of'): lines.append(l[11])
    if 'characters' in review:
        lines += [f"{l[5]}: {review['characters']} {l[6]}, ~{review['estimated_tokens']} {l[7]}", l[13]]
    else: lines.append(f"{l[5]}: {review['bytes']} bytes")
    lines += [f"{l[8]}: {loss.get('images', 0)} / {loss.get('media', 0)}",
              f"{l[9]}: {sum(v for k, v in loss.items() if k not in {'images', 'media'})}",
              f"{l[10]}: {review.get('hidden_chapters_skipped', 0)}", l[12]]
    if review.get('estimated_tokens', 0) > review.get('reference_document_max_tokens', 24000):
        lines += ['', l[14]]
    return '\n'.join(lines)
