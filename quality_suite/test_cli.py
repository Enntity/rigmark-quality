import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from . import cli


def tool_response(name, arguments, usage):
    return {'model': 'test', 'usage': usage, 'choices': [{
        'finish_reason': 'tool_calls',
        'message': {'role': 'assistant', 'content': None, 'tool_calls': [
            {'id': 'call', 'type': 'function',
             'function': {'name': name, 'arguments': json.dumps(arguments)}}]}}]}


CAP = 100


def run_ticket_task(usage=None, model='test', observed=('test',) * 3):
    responses = [
        tool_response('ticket_search', {'tenant': 'acorn', 'title': 'Export stuck'},
                      {'completion_tokens': 10}),
        tool_response('ticket_update', {'id': 'AC-17', 'priority': 'high'}, usage),
        {'usage': {'completion_tokens': 5}, 'choices': [{
            'finish_reason': 'stop',
            'message': {'role': 'assistant', 'content': 'AC-17 is now high.'}}]}]
    responses = [{**response, 'model': name} for response, name in zip(responses, observed)]
    with (tempfile.TemporaryDirectory() as directory,
          mock.patch.object(cli, 'completion', side_effect=responses),
          mock.patch.object(cli.runtime, 'image_id', return_value='test')):
        return cli.run_task('ticket-routing', model, Path(directory), None, 'unused',
                            'http://unused/v1', 'none', 0, 60, None, 'default', CAP)


class OutputCapTests(unittest.TestCase):
    def test_response_over_the_cap_is_recorded_but_not_applied(self):
        result = run_ticket_task({'completion_tokens': CAP + 1})
        self.assertEqual(result['failure'], 'server exceeded output token cap')
        self.assertEqual([c['name'] for c in result['calls']], ['ticket_search'])
        self.assertEqual(result['events'][-1]['usage'], {'completion_tokens': CAP + 1})
        self.assertFalse(result['checks']['target'])
        self.assertFalse(result['artefact_passed'])
        self.assertFalse(result['conversation_finished'])

    def test_response_at_the_cap_or_without_usage_is_applied(self):
        for usage in ({'completion_tokens': CAP}, {}, None):
            with self.subTest(usage=usage):
                result = run_ticket_task(usage)
                self.assertIsNone(result['failure'])
                self.assertTrue(result['passed'], result['checks'])


class ObservedModelTests(unittest.TestCase):
    GLM = 'glm-5.3-flash'
    BACKEND = 'nvidia/GLM-5.3-Flash-NVFP4'

    def test_requested_name_or_its_known_backend_matches(self):
        for model, name in (('test', 'test'), (self.GLM, self.GLM), (self.GLM, self.BACKEND)):
            with self.subTest(model=model, observed=name):
                self.assertTrue(run_ticket_task(model=model, observed=(name,) * 3)['passed'])

    def test_other_missing_or_changing_names_do_not_match(self):
        for model, observed in (('test', ('other',) * 3), ('test', (None,) * 3),
                                (self.GLM, ('test',) * 3),
                                (self.GLM, (self.GLM, self.BACKEND, self.GLM))):
            with self.subTest(model=model, observed=observed):
                result = run_ticket_task(model=model, observed=observed)
                self.assertFalse(result['model_match'])
                self.assertFalse(result['artefact_passed'])


class GoFormatTests(unittest.TestCase):
    def test_formatting_is_reported_but_does_not_fail_the_task(self):
        passed = {'exit_code': 0, 'timeout': False, 'output': ''}
        for listed, clean in (('pool.go\n', False), ('', True)):
            with (self.subTest(gofmt_output=listed), tempfile.TemporaryDirectory() as directory,
                  mock.patch.object(cli.runtime, 'run', side_effect=lambda *a: dict(passed)),
                  mock.patch.object(cli.subprocess, 'run', return_value=mock.Mock(
                      returncode=0, stdout=listed))):
                workspace = cli.make_workspace('go-worker-pool', Path(directory), None)
                with (workspace / 'pool_test.go').open('a') as tests:
                    tests.write('func TestMore(t *testing.T) { t.Log("more") }\n')
                checks, result = cli.grade_coding('go-worker-pool', workspace, 'unused', None)
                self.assertTrue(all(checks.values()), checks)
                self.assertNotIn('gofmt', checks)
                self.assertIs(result['gofmt'], clean)


if __name__ == '__main__':
    unittest.main()
