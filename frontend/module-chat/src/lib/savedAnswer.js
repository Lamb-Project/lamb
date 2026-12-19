import { savedTurn } from './studentChat.js';

/**
 * Read the authoritative transcript after a lost response. An active writer
 * can be between saving the question and saving the answer. Wait only for
 * reads. Never repeat the original turn, upload or conversation creation.
 * @template {{messages:{id:string,role:string,interrupted?:boolean}[],revision:number,answer_pending?:boolean}} T
 * @param {() => Promise<T>} read
 * @param {{requestId:string, revision:number, uncertain:boolean}} turn
 * @param {(ms:number)=>Promise<void>} [pause]
 */
export async function savedAnswer(read, turn, pause = ms => new Promise(resolve => setTimeout(resolve, ms))) {
	const delays = [0, 180, 350, 600, 1000, 1800];
	for (const ms of delays) {
		if (ms) await pause(ms);
		const saved = await read();
		const result = savedTurn(saved.messages, turn.requestId);
		if (result === 'complete' || result === 'interrupted') return { saved, result };
		// If we lost the POST before it reached LAMB, even the first read can arrive first.
		const racing = result === 'missing' && turn.uncertain && saved.revision === turn.revision;
		const finishing = result === 'unanswered' && saved.answer_pending !== false;
		if (!racing && !finishing) return { saved, result };
		if (ms === delays.at(-1) && racing) return { saved, result };
	}
	return null;
}
