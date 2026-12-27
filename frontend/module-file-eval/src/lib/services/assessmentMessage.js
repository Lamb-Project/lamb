// Translate known errors and retain useful validation feedback from older servers.
// Unstructured proxy bodies are never a user-facing error message.
/** @param {unknown} error @param {(id: string) => string} translate */
export function assessmentMessage(error, translate) {
	const message = error instanceof Error ? error.message : '';
	const status = error instanceof Error && 'status' in error ? error.status : null;
	const code = error instanceof Error && 'code' in error ? error.code : null;
	if (code === 'assessment_closed') return translate('fileEval.interface.closed');
	if (code === 'grade_changed') return translate('fileEval.interface.gradeChanged');
	if (code === 'pdf_too_large') return translate('fileEval.interface.tooLarge');
	if (status === 401) return translate('fileEval.interface.expired');
	if (status === 403) return translate('fileEval.interface.launch');
	if (typeof status === 'number' && status >= 500) return translate('fileEval.interface.unavailable');
	if (error instanceof TypeError || (error instanceof Error && error.name === 'AbortError')) {
		return translate('fileEval.interface.offline');
	}
	if (error instanceof SyntaxError) return translate('fileEval.interface.unexpected');
	switch (message) {
		case 'Invalid grading view':
		case 'Invalid submission view':
			return translate('fileEval.interface.invalidView');
		case 'Only PDF files can be submitted. Save your document as PDF and upload it again.':
			return translate('fileEval.interface.pdfOnly');
		case 'Only the original uploader can replace this submission.':
			return translate('fileEval.interface.leaderOnly');
		case 'No evaluator configured for this activity':
			return translate('fileEval.interface.noEvaluator');
		case 'File not found on disk':
		case 'No submission':
			return translate('fileEval.interface.missingFile');
	}
	return message || translate('fileEval.interface.unexpected');
}
