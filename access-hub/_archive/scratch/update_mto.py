import os

file_path = r"D:\inventory\frontend\app\transactions\mto.tsx"
with open(file_path, "r", encoding="utf-8") as f:
    content = f.read()

# 1. Update import
old_import = "import apiClient from '../../lib/api';"
new_import = "import apiClient, { hubClient } from '../../lib/api';"
if old_import in content:
    content = content.replace(old_import, new_import, 1)

# 2. Update post call in handleSubmit
old_block = """        try {
            await apiClient.post('/api/mto', {
                employee_name: user.name,
                project: selectedProject,
                entries: validEntries,
            });

            setSuccessModal({ visible: true, count: validEntries.length });"""

new_block = """        try {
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

if old_block in content:
    content = content.replace(old_block, new_block, 1)
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(content)
    print("SUCCESS: mto.tsx updated.")
else:
    print("WARNING: Target block not found in mto.tsx.")
