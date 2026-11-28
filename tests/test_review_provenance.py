import hashlib
import unittest

from eval.review_provenance import version_review


class ReviewProvenanceTests(unittest.TestCase):
    def test_agent_review_requires_actual_model_and_prompt(self):
        base = {'review_type':'agent_assisted','result':'pass','reason':'checked'}
        for fields in ({}, {'reviewer_model':'actual-model'}):
            with self.assertRaises(ValueError):
                version_review({**base,**fields})

    def test_agent_prompt_digest_is_computed_and_cannot_be_supplied(self):
        review = version_review({'review_type':'agent_assisted','reviewer_model':'actual-model',
                                 'review_prompt':'核对适用范围','review_prompt_sha256':'forged'})
        self.assertEqual(review['review_prompt_sha256'], hashlib.sha256('核对适用范围'.encode()).hexdigest())
        self.assertEqual(review['provenance_version'],1)
        self.assertIn('reviewed_at',review)

    def test_human_review_does_not_invent_a_model_version(self):
        review = version_review({'result':'pass','reason':'人工检查'})
        self.assertEqual(review['review_type'],'human')
        self.assertIsNone(review['reviewer_model'])


if __name__ == '__main__':
    unittest.main()
