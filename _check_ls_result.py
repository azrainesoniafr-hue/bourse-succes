import pymongo, json
c = pymongo.MongoClient('mongodb://mongodb:27017')
col = c['msi_meta5_db']['strategy_validations']
doc = col.find_one(
    {'strategy_name': {'$in': ['LIQUIDITY_SWEEP', 'LIQUIDITY_SWEEP_REVERSAL']}, 'symbol': 'EURUSD'},
    sort=[('validated_at', -1)],
)
if doc:
    doc.pop('_id', None)
    print(json.dumps(doc, indent=1, default=str)[:2500])
else:
    print('aucun doc')
