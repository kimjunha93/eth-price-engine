import unittest
from eth_flow_v6 import spot_delta

def row(start, total, buy):
    return [start,0,0,0,0,total,start+3599999,0,0,buy]

class FlowTests(unittest.TestCase):
    def test_delta_and_gap(self):
        rows=[row(0,10,7),row(3600000,10,4),row(10800000,8,5)]
        self.assertEqual([x["segment_cvd_eth"] for x in spot_delta(rows,14400000)],[4,2,2])
    def test_unclosed(self):
        self.assertEqual(spot_delta([row(0,10,7)],1000),[])
    def test_invalid(self):
        with self.assertRaises(ValueError):
            spot_delta([row(0,10,11)],3600000)
    def test_duplicate(self):
        with self.assertRaises(ValueError):
            spot_delta([row(0,10,7),row(0,10,7)],3600000)

if __name__=="__main__":
    unittest.main()
