<a id="choose-grounding"></a>
# Cómo elegir las fuentes del asistente

Empieza por los materiales y la tarea de aprendizaje. Si el alumnado necesita práctica general y ninguna fuente concreta determina las respuestas, puede bastar un asistente sin fuentes externas. Si las respuestas deben salir de los documentos del curso, usa una base de conocimiento con documentos de una biblioteca. El educador selecciona y sube los archivos locales con la interfaz.

La recuperación puede omitir fragmentos relevantes: diseña preguntas que comprueben la cobertura e inspecciona el contexto construido antes de confiar en las respuestas.

Cuando una prueba muestra que no se recuperó un fragmento necesario, la solución es ampliar el alcance de la recuperación, no cambiar de procesador: busca la posición del fragmento con lamb kb query KB_ID TEXTO --top-k 10, sube el top-k del asistente (por ejemplo, de 3 a 5) o corrige la fuente o su troceado, y repite la misma prueba. Cambiar de procesador no alcanza un fragmento que queda por debajo del corte. La recuperación que tiene en cuenta la conversación reescribe la consulta a partir de los turnos anteriores: puede ayudar en las preguntas de seguimiento, no en una primera pregunta, y necesita el modelo pequeño y rápido de la organización; el mapa de capacidades dice qué hace en esta organización. La reescritura añade latencia y otra posible fuente de error: prueba también casos de seguimiento. Pregunta por el tamaño y la estabilidad del material y las necesidades de seguimiento; mencionar un documento no justifica crear una base de conocimiento.
