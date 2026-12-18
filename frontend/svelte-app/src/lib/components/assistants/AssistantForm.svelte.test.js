// src/lib/components/assistants/AssistantForm.svelte.test.js
import { describe, test, expect, vi } from 'vitest';
import '@testing-library/jest-dom/vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/svelte';

// Mock the assistantConfigStore before any imports
vi.mock('$lib/stores/assistantConfigStore', async () => {
	const { writable } = await import('svelte/store');
	const defaultState = {
		loading: false,
		error: null,
		systemCapabilities: {
			prompt_processors: ['default_processor', 'template_validator_processor'],
			connectors: {
				openai: {
					available_llms: ['gpt-4', 'gpt-3.5-turbo'],
					models: [
						{ id: 'gpt-4', forced_capabilities: {}, accepts_temperature: true },
						{ id: 'o3', forced_capabilities: {}, accepts_temperature: false },
						{ id: 'gpt-3.5-turbo', forced_capabilities: {} }
					],
					metadata: {
						description: 'OpenAI connector',
						capabilities: { vision_input: true }
					}
				}
			},
			rag_processors: [
				'simple_rag',
				'no_rag',
				'single_file_rag',
				'rubric_rag',
				'hierarchical_rag'
			]
		},
		configDefaults: {
			config: {
				system_prompt: 'Default system prompt',
				prompt_template: '',
				prompt_processor: 'default_processor',
				connector: 'openai',
				llm: 'gpt-4',
				rag_processor: 'no_rag',
				RAG_Top_k: '3',
				rag_placeholders: ['{context}', '{user_input}']
			}
		},
		lastLoadedTimestamp: Date.now()
	};
	const store = writable(defaultState);
	return {
		assistantConfigStore: {
			subscribe: store.subscribe,
			loadConfig: vi.fn(),
			reset: vi.fn(),
			clearCache: vi.fn()
		}
	};
});

vi.mock('$lib/i18n', async () => {
	const { readable } = await import('svelte/store');
	return {
		_: readable((key, opts) => opts?.default || key),
		locale: readable('en'),
		waitLocale: vi.fn().mockResolvedValue(undefined),
		setupI18n: vi.fn()
	};
});

vi.mock('$lib/services/knowledgeBaseService', () => ({
	getUserKnowledgeBases: vi.fn().mockResolvedValue([]),
	getSharedKnowledgeBases: vi.fn().mockResolvedValue([])
}));

vi.mock('$lib/services/assistantService', () => ({
	UnconfirmedAssistantSave: class extends Error {},
	createAssistant: vi.fn().mockResolvedValue({ assistant_id: 99 }),
	updateAssistant: vi.fn().mockResolvedValue({ assistant_id: 1 }),
	getSystemCapabilities: vi.fn().mockResolvedValue({})
}));

vi.mock('$lib/services/rubricService', () => ({
	fetchAccessibleRubrics: vi.fn().mockResolvedValue({ rubrics: [] })
}));

vi.mock('$lib/services/apiClient', () => ({
	apiFetch: vi.fn().mockResolvedValue({ ok: true, json: () => Promise.resolve({}) }),
	apiJson: vi.fn().mockResolvedValue([])
}));

vi.mock('$lib/stores/templateStore', async () => {
	const { writable } = await import('svelte/store');
	return {
		openTemplateSelectModal: vi.fn(),
		templateSelectModalOpen: writable(false)
	};
});

vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/paths', () => ({ base: '' }));
vi.mock('$app/environment', () => ({ browser: true }));

describe('AssistantForm.svelte — baseline contract tests', () => {
	describe('Create mode (assistant=null)', () => {
		test('renders the create mode title', async () => {
			const component = await import('./AssistantForm.svelte');
			const { container } = render(component.default, {
				props: { assistant: null }
			});

			await waitFor(() => {
				const heading = container.querySelector('h2');
				expect(heading).toBeInTheDocument();
			});
		});

		test('renders name input as editable', async () => {
			const component = await import('./AssistantForm.svelte');
			render(component.default, { props: { assistant: null } });

			await waitFor(() => {
				const nameInput =
					screen.queryByLabelText(/name/i) || document.getElementById('assistant-name');
				expect(nameInput).toBeInTheDocument();
			});
		});

		test('renders description textarea', async () => {
			const component = await import('./AssistantForm.svelte');
			render(component.default, { props: { assistant: null } });

			await waitFor(() => {
				const desc = document.getElementById('assistant-description');
				expect(desc).toBeInTheDocument();
			});
		});

		test('renders system prompt textarea', async () => {
			const component = await import('./AssistantForm.svelte');
			render(component.default, { props: { assistant: null } });

			await waitFor(() => {
				const sp = document.getElementById('system-prompt');
				expect(sp).toBeInTheDocument();
			});
		});

		test('shows just Default and Fast in simple mode', async () => {
			const component = await import('./AssistantForm.svelte');
			render(component.default, { props: { assistant: null } });
			const role = await screen.findByLabelText('modelChoice.label');
			if (!(role instanceof HTMLSelectElement)) throw new Error('Expected the model role selector');
			expect(role.value).toBe('default');
			expect(Array.from(role.options, (option) => option.value)).toEqual(['default', 'fast']);
			await fireEvent.change(role, { target: { value: 'fast' } });
			expect(role.value).toBe('fast');
			expect(document.getElementById('connector')).toBeNull();
			expect(document.getElementById('llm')).toBeNull();
		});

		test('temperature is advanced, model-aware and retains the creator choice', async () => {
			const component = await import('./components/ConfigurationPanel.svelte');
			const { container, rerender } = render(component.default, { props: {
				formState: 'create', selectedConnector: 'openai', selectedLlm: 'gpt-4',
				onchange: vi.fn(), onFilesChanged: vi.fn(),
				connectorsList: ['openai', 'bypass', 'banana_img'], availableModels: ['gpt-4', 'o3']
			} });
			const control = () => container.querySelector('input[name="temperature"]:checked');
			expect(control()).toBeNull();
			await fireEvent.click(screen.getByText('assistants.form.advancedMode'));
			expect(control()?.getAttribute('value')).toBe('standard');
			expect(container.querySelectorAll('input[name="temperature"]')).toHaveLength(3);
			await fireEvent.click(screen.getByRole('radio', { name: /temperature.high/ }));
			await fireEvent.change(screen.getByLabelText('Language Model (LLM)'), { target: { value: 'o3' } });
			expect(control()).toBeNull();
			expect(screen.getByTestId('temperature-fixed')).toBeInTheDocument();
			await fireEvent.change(screen.getByLabelText('Language Model (LLM)'), { target: { value: 'gpt-4' } });
			expect(control()?.getAttribute('value')).toBe('high');
			for (const selectedConnector of ['bypass', 'banana_img']) {
				await rerender({ selectedConnector });
				expect(control()).toBeNull();
				expect(screen.queryByTestId('temperature-fixed')).toBeNull();
			}
		});

		test('renders save button', async () => {
			const component = await import('./AssistantForm.svelte');
			render(component.default, { props: { assistant: null } });

			await waitFor(() => {
				const saveBtn = screen.getByRole('button', { name: /save/i });
				expect(saveBtn).toBeInTheDocument();
			});
		});
	});

	describe('Edit mode (assistant with data)', () => {
		test('renders with edit title when assistant is provided', async () => {
			const component = await import('./AssistantForm.svelte');
			const { container } = render(component.default, {
				props: {
					assistant: {
						id: 1,
						name: '1_test_assistant',
						description: 'Test',
						system_prompt: 'You are helpful.',
						prompt_template: 'Template',
						RAG_Top_k: 5,
						metadata: JSON.stringify({
							prompt_processor: 'default_processor',
							connector: 'openai',
							llm: 'gpt-4',
							rag_processor: 'simple_rag',
							capabilities: { vision: false, image_generation: false }
						})
					}
				}
			});

			await waitFor(() => {
				const heading = container.querySelector('h2');
				expect(heading).toBeInTheDocument();
			});
		});
	});

	describe('Form submission', () => {
		function pendingWrite() {
			let resolve = /** @type {(value: Record<string, number>) => void} */ (() => {});
			let reject = /** @type {(reason: Error) => void} */ (() => {});
			const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
			return { promise, resolve, reject };
		}

		/** @param {string} id */
		function field(id) {
			const element = document.getElementById(id);
			if (!(element instanceof HTMLElement)) throw new Error('Missing ' + id);
			return element;
		}

		/** @param {number} id */
		function lesson(id) {
			return {
				id, name: 'Course' + id, description: 'Lesson ' + id,
				system_prompt: 'Explain.', prompt_template: '{user_input}',
				metadata: JSON.stringify({ connector: 'openai', llm: 'gpt-4', rag_processor: 'no_rag' })
			};
		}

		test('protects the submitted draft, rejects duplicate submits and allows a retry after failure', async () => {
			const { createAssistant } = await import('$lib/services/assistantService');
			const { default: Editor } = await import('./AssistantForm.svelte');
			const saved = vi.fn();
			const write = pendingWrite();
			vi.mocked(createAssistant).mockClear().mockReturnValueOnce(write.promise);
			render(Editor, { props: { assistant: null, onFormSuccess: saved } });
			const form = field('assistant-form-main');
			await fireEvent.input(field('assistant-name'), { target: { value: 'Rocks' } });
			await fireEvent.input(field('assistant-description'), { target: { value: 'Compare samples' } });
			await fireEvent.submit(form);
			expect(field('assistant-description')).toBeDisabled();
			expect(field('system-prompt')).toBeDisabled();
			expect(screen.getByText('Import from JSON').closest('button')).toBeDisabled();
			await fireEvent.submit(form);
			expect(createAssistant).toHaveBeenCalledTimes(1);
			write.reject(new Error('Interrupted save'));
			await waitFor(() => expect(field('assistant-name')).toBeEnabled());
			expect(field('assistant-description')).toHaveValue('Compare samples');
			expect(saved).not.toHaveBeenCalled();
			await fireEvent.submit(form);
			await waitFor(() => expect(saved).toHaveBeenCalledWith({ assistantId: 99 }));
			expect(createAssistant).toHaveBeenCalledTimes(2);
		});

		test('a creation that finishes after leaving cannot navigate away from the next class', async () => {
			const { createAssistant } = await import('$lib/services/assistantService');
			const { default: Editor } = await import('./AssistantForm.svelte');
			const saved = vi.fn();
			const write = pendingWrite();
			vi.mocked(createAssistant).mockClear().mockReturnValueOnce(write.promise);
			const { unmount } = render(Editor, { props: { assistant: null, onFormSuccess: saved } });
			await fireEvent.input(field('assistant-name'), { target: { value: 'Biology' } });
			await fireEvent.submit(field('assistant-form-main'));
			expect(createAssistant).toHaveBeenCalledTimes(1);
			unmount();
			write.resolve({ assistant_id: 23 });
			await write.promise;
			expect(saved).not.toHaveBeenCalled();
		});

		test.each(['success', 'failure'])('late %s cannot disturb a new edit in the same component', async outcome => {
			const { updateAssistant } = await import('$lib/services/assistantService');
			const { default: Editor } = await import('./AssistantForm.svelte');
			const saved = vi.fn();
			const first = pendingWrite();
			const second = pendingWrite();
			vi.mocked(updateAssistant).mockClear().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
			const { rerender } = render(Editor, { props: { assistant: lesson(1), onFormSuccess: saved } });
			await fireEvent.submit(field('assistant-form-main'));
			expect(updateAssistant).toHaveBeenCalledTimes(1);
			await rerender({ assistant: lesson(2), onFormSuccess: saved });
			expect(field('assistant-description')).toBeEnabled();
			await fireEvent.input(field('assistant-description'), { target: { value: 'Newer draft' } });
			await fireEvent.submit(field('assistant-form-main'));
			expect(updateAssistant).toHaveBeenCalledTimes(2);
			if (outcome === 'success') first.resolve({ assistant_id: 1 });
			else first.reject(new Error('Old failure'));
			await first.promise.catch(() => {});
			await waitFor(() => expect(field('assistant-description')).toBeDisabled());
			expect(field('assistant-description')).toHaveValue('Newer draft');
			expect(screen.queryByText(/Old failure/)).not.toBeInTheDocument();
			expect(saved).not.toHaveBeenCalled();
			second.resolve({ assistant_id: 2 });
			await waitFor(() => expect(saved).toHaveBeenCalledWith({ assistantId: 2 }));
			expect(saved).toHaveBeenCalledTimes(1);
		});

		test('calls createAssistant on submit in create mode with valid data', async () => {
			const { createAssistant } = await import('$lib/services/assistantService');
			const component = await import('./AssistantForm.svelte');
			render(component.default, { props: { assistant: null } });

			await waitFor(() => {
				const nameInput = document.getElementById('assistant-name');
				expect(nameInput).toBeInTheDocument();
			});

			const nameInput = document.getElementById('assistant-name');
			await fireEvent.input(nameInput, { target: { value: 'test_assistant' } });

			const form = document.getElementById('assistant-form-main');
			expect(form).toBeInTheDocument();

			await fireEvent.submit(form);

			await waitFor(
				() => {
					expect(createAssistant).toHaveBeenCalled();
				},
				{ timeout: 5000 }
			);
		});
	});
});

describe('AssistantForm.svelte — behavioral test coverage', () => {
	describe('Edit mode', () => {
		test('populates name field from assistant data', async () => {
			const component = await import('./AssistantForm.svelte');
			render(component.default, {
				props: {
					assistant: {
						id: 1,
						name: '1_test_assistant',
						description: 'Test',
						system_prompt: 'You are helpful.',
						prompt_template: 'Template',
						RAG_Top_k: 5,
						metadata: JSON.stringify({
							prompt_processor: 'default_processor',
							connector: 'openai',
							llm: 'gpt-4',
							rag_processor: 'simple_rag',
							capabilities: { vision: false, image_generation: false }
						})
					}
				}
			});

			await waitFor(() => {
				const nameInput = document.getElementById('assistant-name');
				expect(nameInput).toBeInTheDocument();
				// populateFormFields strips the numeric prefix from names
				expect(nameInput.value).toBe('test_assistant');
			});
		});

		test('populates LLM selection from assistant metadata', async () => {
			const component = await import('./AssistantForm.svelte');
			render(component.default, {
				props: {
					assistant: {
						id: 1,
						name: '1_test_assistant',
						description: 'Test',
						system_prompt: 'You are helpful.',
						prompt_template: 'Template',
						RAG_Top_k: 5,
						metadata: JSON.stringify({
							prompt_processor: 'default_processor',
							connector: 'openai',
							llm: 'gpt-4',
							rag_processor: 'simple_rag',
							capabilities: { vision: false, image_generation: false }
						})
					}
				}
			});

			const role = await screen.findByLabelText('modelChoice.label');
			if (!(role instanceof HTMLSelectElement)) throw new Error('Expected the model role selector');
			expect(role.value).toBe('named');
			await fireEvent.click(screen.getByText('assistants.form.advancedMode'));
			expect(document.getElementById('connector')).toBeInTheDocument();
			await waitFor(() => {
				const llm = document.getElementById('llm');
				expect(llm).toBeInTheDocument();
				expect(llm.value).toBe('gpt-4');
			});
		});
	});

	describe('Form validation', () => {
		test('shows error when submitting with empty name', async () => {
			const component = await import('./AssistantForm.svelte');
			render(component.default, {
				props: { assistant: null }
			});

			await waitFor(() => {
				const form = document.getElementById('assistant-form-main');
				expect(form).toBeInTheDocument();
			});

			const form = document.getElementById('assistant-form-main');
			await fireEvent.submit(form);

			await waitFor(() => {
				const errorEl = screen.getByRole('alert');
				expect(errorEl).toHaveTextContent('assistants.errorTitle');
				expect(errorEl.textContent).toMatch(/name/i);
			});
		});
	});

	describe('Form submission', () => {
		test('submit payload contains the entered name', async () => {
			const { createAssistant } = await import('$lib/services/assistantService');
			const component = await import('./AssistantForm.svelte');
			render(component.default, { props: { assistant: null } });

			await waitFor(() => {
				const nameInput = document.getElementById('assistant-name');
				expect(nameInput).toBeInTheDocument();
			});

			const nameInput = document.getElementById('assistant-name');
			await fireEvent.input(nameInput, { target: { value: 'valid_name' } });

			const form = document.getElementById('assistant-form-main');
			await fireEvent.submit(form);

			await waitFor(() => {
				expect(createAssistant).toHaveBeenCalledWith(
					expect.objectContaining({ name: 'valid_name' })
				);
			});
		});
	});

	describe('RAG processor switching', () => {
		test('no_rag processor hides KB-related UI elements', async () => {
			const component = await import('./AssistantForm.svelte');
			render(component.default, { props: { assistant: null } });

			await waitFor(() => {
				const ragSelect = document.getElementById('rag-processor');
				expect(ragSelect).toBeInTheDocument();
				expect(ragSelect.value).toBe('no_rag');
			});

			// KB selector panel (RagOptionsPanel) should not be rendered when no_rag is selected
			expect(screen.queryByText('RAG Options')).toBeNull();
		});
	});

	describe('Connector change', () => {
		test('LLM dropdown has options populated for the active connector', async () => {
			const component = await import('./AssistantForm.svelte');
			render(component.default, { props: { assistant: null } });

			const role = await screen.findByLabelText('modelChoice.label');
			if (!(role instanceof HTMLSelectElement)) throw new Error('Expected the model role selector');
			expect(role.value).toBe('default');
			await fireEvent.click(screen.getByText('assistants.form.advancedMode'));
			await fireEvent.change(role, { target: { value: 'named' } });
			expect(document.getElementById('connector')).toBeInTheDocument();
			await waitFor(() => {
				const llm = document.getElementById('llm');
				expect(llm).toBeInTheDocument();
				expect(llm.options.length).toBeGreaterThan(1);
			});
		});
	});
});
