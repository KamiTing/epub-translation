import assert from 'node:assert/strict';
import {resumeProfiles} from '../ui/workRequestState.mjs';
const old={translation:{backend:'codex',model:'gpt-6-luna'},understanding:{backend:'chat',base_url:'https://old.example/v1',model:'old',output_mode:'structured'}};
const current={translation:{backend:'chat',model:'new',api_key:'do-not-copy'},understanding:{backend:'chat',base_url:'https://new.example/v1',model:'new',api_key:'do-not-copy'}};
assert.deepEqual(resumeProfiles(old,current),old);
const matched={...current,understanding:{...old.understanding,api_key:'memory-only'}};
const result=resumeProfiles(old,matched);assert.equal(result.understanding.api_key,'memory-only');assert.equal(old.understanding.api_key,undefined);assert.equal(result.translation.output_mode,undefined);
console.log('Resume uses exact saved settings; credentials stay with matching endpoint/model; saved config is not mutated.');
