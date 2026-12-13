import assert from 'node:assert/strict';
import {reviewPolicy,confirmationScope,chooseReviewMode,chooseConfirmationScope,reviewPolicyLabel,requestExtra} from '../ui/reviewPolicy.mjs';
assert.equal(reviewPolicy({adoption:'automatic'}).review_mode,'human');
assert.equal(confirmationScope({adoption:'automatic'}),'issues');
for(const scope of ['issues','changes','all']){
 const manual=chooseConfirmationScope({},scope);
 assert.equal(confirmationScope(manual),scope);
 assert.equal(manual.review_mode,'human');
 const machine=chooseReviewMode(manual,'machine');
 assert.equal(machine.adoption,'automatic');assert.equal(machine.manual_scope,'changes_and_issues');
 assert.equal(reviewPolicyLabel(machine),'交由機器處理');
 assert.equal(chooseReviewMode(machine,'human').review_mode,'human');
}
console.log('審查方式與舊設定相容性：通過');

import {selectionLabel,outcomeText,pipelineProgress} from '../ui/pipelineProgress.mjs';
assert.equal(reviewPolicy().sampling,undefined);
const low={sampling:{percent:20}};
const chosen=requestExtra(low,'x',true);
assert.ok(chosen.sampling.extra.x);
assert.equal(low.sampling.extra,undefined);
assert.deepEqual(requestExtra(chosen,'x',false).sampling.extra,{});
for(const k of ['audit','recheck'])assert.equal(reviewPolicy({...chosen,[k]:false}).sampling,undefined);
assert.deepEqual(chooseReviewMode(chosen,'machine').sampling,chosen.sampling);
const selection={required:3,total:10,mandatory:1,sampled:2,expanded:0,skipped:7,recheck_due:2};
assert.match(selectionLabel(selection),/複查 3\/10 段.*未列入 7 段/);
const outcome=outcomeText({progress:{applied:0,reused:2,not_passed:1,selection,skipped_rechecks:7}});
assert.match(outcome,/先前沿用稿待補查 2 段/);
assert.doesNotMatch(outcome,/本次通過/);

const partial=pipelineProgress({stage:'done',state:'completed',progress:{selection,skipped_rechecks:7,applied:0,reused:0,not_passed:0}});
assert.match(partial,/7 段僅經首查/);
assert.doesNotMatch(partial,/本章所選模型檢查通過/);
