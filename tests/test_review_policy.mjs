import assert from 'node:assert/strict';
import {reviewPolicy,confirmationScope,chooseReviewMode,chooseConfirmationScope,reviewPolicyLabel} from '../ui/reviewPolicy.mjs';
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
