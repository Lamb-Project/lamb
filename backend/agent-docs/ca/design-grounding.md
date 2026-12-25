<a id="choose-grounding"></a>
# Com triar les fonts de l’assistent

Comença pels materials i per la tasca d’aprenentatge. Si l’alumnat necessita pràctica general i les respostes no han de seguir una font concreta, pot ser suficient un assistent sense fonts externes. Si les respostes han de sortir dels documents del curs, fes servir una base de coneixement amb documents d’una biblioteca. L’educador selecciona i puja els fitxers locals amb la interfície.

La recuperació pot ometre fragments rellevants: prepara preguntes que comprovin la cobertura i inspecciona el context construït abans de confiar en les respostes.

Quan una prova mostra que no s’ha recuperat un fragment necessari, la solució és ampliar l’abast de la recuperació, no canviar de processador: busca la posició del fragment amb lamb kb query KB_ID TEXT --top-k 10, puja el top-k de l’assistent (per exemple, de 3 a 5) o corregeix la font o la manera de trossejar-la, i repeteix la mateixa prova. Canviar de processador no arriba a un fragment que queda per sota del tall. La recuperació que té en compte el context de la conversa reescriu la consulta a partir dels torns anteriors: pot ajudar en les preguntes de seguiment, no en una primera pregunta, i necessita el model petit i ràpid de l’organització; el mapa de capacitats diu què fa en aquesta organització. La reescriptura afegeix temps de resposta i una altra possible font d’error: prova també casos de seguiment. Pregunta per la mida, l’estabilitat dels materials i les necessitats de seguiment; esmentar un document no justifica crear una base de coneixement.
