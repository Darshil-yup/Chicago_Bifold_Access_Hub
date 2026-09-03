from resolvers import resolve_part_id, resolve_user_id, resolve_project_id, resolve_location_id

print("CBF-101GL-DB ->", resolve_part_id("CBF-101GL-DB"))
print("Sunil ->", resolve_user_id("Sunil"))
print("Jessica ->", resolve_user_id("Jessica"))
print("Project 1163 ->", resolve_project_id("1163"))
print("Project 2020-0101-12 ->", resolve_project_id("2020-0101-12"))
print("Project 2021-0308-1 ->", resolve_project_id("2021-0308-1"))
print("Location A-1-'-' ->", resolve_location_id("A", 1, "-"))
print("Location Duplicate D-11-'-' ->", resolve_location_id("D", 11, "-"))
print("DOES-NOT-EXIST ->", resolve_part_id("DOES-NOT-EXIST"))
print("Nobody ->", resolve_user_id("Nobody"))
print("Nonexistent Location ->", resolve_location_id("ZZZ", 99, "X"))
