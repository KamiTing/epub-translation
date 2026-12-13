import assert from 'node:assert/strict';
import {resumeProfiles} from '../ui/workRequestState.mjs';
const old={translation:{backend:'codex',model:'gpt-6-luna'},understanding:{backend:'chat',base_url:'https://old.example/v1',model:'old',output_mode:'structured'}};
const current={translation:{backend:'chat',model:'new',api_key:'do-not-copy'},understanding:{backend:'chat',base_url:'https://new.example/v1',model:'new',api_key:'do-not-copy'}};
assert.deepEqual(resumeProfiles(old,current),old);
const matched={...current,understanding:{...old.understanding,api_key:'memory-only'}};
const result=resumeProfiles(old,matched);assert.equal(result.understanding.api_key,'memory-only');assert.equal(old.understanding.api_key,undefined);assert.equal(result.translation.output_mode,undefined);
console.log('Resume uses exact saved settings; credentials stay with matching endpoint/model; saved config is not mutated.');

import {outcomeText,pipelineProgress} from '../ui/pipelineProgress.mjs';
const pending={stage:'done',state:'needs_attention',
 progress:{review_mode:'machine',applied:2,reused:4,not_passed:0,awaiting_confirmation:1,pending_relationships:2}};
assert.match(outcomeText(pending),/已套用 2 段 · 沿用 4 段/);
assert.match(pipelineProgress(pending),/待人工確認 1 段（已保護）/);
assert.match(pipelineProgress(pending),/保留關係疑點 2 項/);
assert.doesNotMatch(pipelineProgress(pending),/檢查通過|已完成/);
assert.match(pipelineProgress({...pending,result:{local_language:'zh-Hant'}}),/待人工確認 1 段/);
assert.match(pipelineProgress({stage:'done',state:'completed',progress:{check_count:0,applied:0,reused:1,not_passed:0}}),/依設定完成，未經模型檢查/);
assert.match(pipelineProgress({...pending,stage:'apply',progress:{...pending.progress,waiting_apply:3}}),/等待套用校對稿 3 段/);
