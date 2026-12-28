# A custom model for an assistant (#840)

- The **Model** list of an assistant now always offers **Default model**, **Fast model** and **Custom model**. Before, the third one was called "Specific model" and needed Advanced mode.
- **Custom model** opens a list with the models that are enabled in the teacher's current organization.
- If the chosen model stops being available, the assistant uses the organization's default model. The form says so next to the list. The saved choice does not change until the teacher edits and saves the assistant.
- This also covers a model that the provider removed while the organization still lists it. OpenAI and Ollama then answer with the organization's default model, if it is on the same provider. Before, a model removed from an Ollama server gave the student an error.
