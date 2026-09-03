from sync_writer import write_mto_transaction
result = write_mto_transaction({
    'part': 'CBF-101GL-DB', 'employee': 'Sunil', 'project': '1',
    'qty': 1, 'notes': 'SYNC_TEST_LOCKCHECK'
})
print(result)
