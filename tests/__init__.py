import os
import sys
import unittest

PATH = os.path.dirname(os.path.realpath(__file__))
sys.path.append(PATH + "/../")
sys.path.append(PATH + "/minqlx-plugin-tests/src/main/python")
sys.path.append(PATH + "/minqlx-plugin-tests/src/unittest/python")

from .test_balance import TestBalance
from .test_claim import TestClaim
from .test_nicknames import TestNicknames
from .test_teamplay import TestTeamplay
from .test_thanks import TestThanks
from .test_votedelay import TestVotedelay
from .test_webchat import TestWebchat

def suite():
    r = unittest.TestSuite()
    r.addTest(TestBalance())
    r.addTest(TestClaim())
    r.addTest(TestNicknames())
    r.addTest(TestTeamplay())
    r.addTest(TestThanks())
    r.addTest(TestVotedelay())
    r.addTest(TestWebchat())
    return r


if __name__ == '__main__':
    runner = unittest.TextTestRunner()
    runner.run(suite())
