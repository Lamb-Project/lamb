import { readFileSync, readdirSync } from 'node:fs';
import { concerns, messages } from './resilience.js';

const files = readdirSync('src', {recursive:true}).filter(name => name.endsWith('.svelte')).sort();
let problems = 0;
for (const name of files) {
	const filename = 'src/' + name;
	try {
		for (const issue of concerns(readFileSync(filename,'utf8'))) {
			console.error(`${filename}:${issue.line} ${messages[issue.id].replace('{{flag}}',issue.flag)}`);
			problems++;
		}
	} catch (error) {
		console.error(filename, error.message);
		problems++;
	}
}
console.log(`${files.length} Creator components, ${problems} resilience issues`);
if (problems || !files.length) process.exitCode = 1;
