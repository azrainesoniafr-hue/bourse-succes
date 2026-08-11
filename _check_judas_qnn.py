import pymongo, json
c = pymongo.MongoClient('mongodb://mongodb:27017')
col = c['msi_meta5_db']['strategy_validations']
for name in ['ICT_KILLZONE_JUDAS', 'QNN_REGIME']:
    doc = col.find_one({'strategy_name': name, 'symbol': 'EURUSD'}, sort=[('validated_at', -1)])
    if doc:
        doc.pop('_id', None)
        print(f"=== {name} ===")
        print(json.dumps({k: doc.get(k) for k in ('strategy_name','symbol','validated_at','error','approved','walk_forward_windows','duration_s')}, indent=1, default=str))
        t = doc.get('tests') or {}
        print('IS trades:', t.get('in_sample_trades'), '| IS sharpe:', t.get('in_sample_sharpe'),
              '| WF p:', t.get('wf_pvalue'), '| WF pass:', t.get('wf_pass_rate'))
    else:
        print(f'{name}: aucun doc')
