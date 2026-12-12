"""Record the actual unittest result for release verification."""
import json,pathlib,sys,unittest
root=pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0,str(root/'tests'))
suite=unittest.defaultTestLoader.discover(str(root/'tests'),pattern='test_*.py')
result=unittest.TextTestRunner(verbosity=1).run(suite)
report={'passed':result.wasSuccessful(),'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped)}
(root.parent/'presentation-core-validation.json').write_text(json.dumps(report,indent=2),encoding='utf8')
sys.exit(0 if result.wasSuccessful() else 1)
