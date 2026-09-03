import os

file_path = r"D:\inventory\frontend\app\transactions\mto.tsx"
with open(file_path, "r", encoding="utf-8") as f:
    content = f.read()

target_block = """        try {
            await Promise.all(
                validEntries.map((entry) =>
                    hubClient.post('/api/queue', {
                        transaction_type: 'mto',
                        employee_name: user?.name,
                        payload: {
                            part: entry.cbf_part_number,
                            employee: user?.name,
                            project: selectedProject,
                            qty: entry.pulled_quantity > 0 ? entry.pulled_quantity : entry.required_quantity,
                        },
                    })
                )
            );

            setSuccessModal({ visible: true, count: validEntries.length });"""

new_block = """        try {
            await hubClient.post('/api/queue', {
                transaction_type: 'mto',
                employee_name: user?.name,
                payload: {
                    employee: user?.name,
                    project: selectedProject,
                    items: validEntries.map((entry) => ({
                        part: entry.cbf_part_number,
                        qty: entry.pulled_quantity > 0 ? entry.pulled_quantity : entry.required_quantity,
                    })),
                },
            });

            setSuccessModal({ visible: true, count: validEntries.length });"""

if target_block in content:
    content = content.replace(target_block, new_block, 1)
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(content)
    print("SUCCESS: mto.tsx updated to single batch POST.")
else:
    print("WARNING: target_block not found in mto.tsx")
