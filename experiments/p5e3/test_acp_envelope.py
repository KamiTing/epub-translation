import json
import unittest
from acp_envelope import permission

class TestScoped(unittest.TestCase):
    def setUp(self):
        self.args={'request_id':'r'}
        self.raw=dict(ServerName='epub',ToolName='epub_get_assignment',Arguments=self.args)
        self.q=dict(sessionId='s',toolCall=dict(name='call_mcp_tool',rawInput=self.raw),
                    options=[dict(kind='allow_always',optionId='persist'),dict(kind='allow_once',optionId='once')])
    def test_allowed(self):
        for name in ('epub_get_assignment','epub_get_context','epub_get_review_text','epub_submit_candidates'):
            self.raw['ToolName']=name
            self.assertEqual(permission(self.q,'r','s'),dict(outcome='selected',optionId='once'))
        for name in ('epub_get_assignment','mcp_epub_epub_get_assignment'):
            self.q['toolCall']=dict(name=name,rawInput=self.args)
            self.assertEqual(permission(self.q,'r','s')['optionId'],'once')
    def test_refuse(self):
        for raw in (dict(self.raw,Arguments={'request_id':'not-r'}),dict(self.raw,ServerName='other'),
                    dict(self.raw,ToolName='read_file'),dict(self.raw,ToolName='mcp_epub_epub_get_context'),
                    dict(self.raw,Arguments=json.dumps(self.args)),dict(self.raw,request_id='r'),{},
                    dict(self.raw,ToolName=[]),dict(self.raw,Arguments=[])):
            self.assertEqual(permission(dict(self.q,toolCall=dict(name='call_mcp_tool',rawInput=raw)),'r','s')['outcome'],'cancelled')
        for v in (None,{},dict(self.q,sessionId='bad'),dict(self.q,options=[]),dict(self.q,options=self.q['options']*2),
                  dict(self.q,options=[dict(kind='allow_always',optionId='persistent')]),
                  dict(self.q,toolCall={'title':'call_mcp_tool','rawInput':self.raw})):
            self.assertEqual(permission(v,'r','s')['outcome'],'cancelled')
if __name__=='__main__':unittest.main()