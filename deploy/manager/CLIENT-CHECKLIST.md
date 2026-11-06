# Access Hub Manager: client checks

These are the checks that cannot be automated. Run them on a PC that has the Access Hub installed, with the update package in the update folder on the mapped drive. Tick each box when it is true.

- [ ] The program starts with a double-click on `AccessHub-Manager.exe` from the mapped drive (`Z:`).
- [ ] Update copies the package to the local PC first, then asks for administrator rights once (one UAC prompt).
- [ ] The progress screen ticks every step and ends on **Open dashboard**.
- [ ] A damaged package (checksum does not match) is refused with a plain message, and nothing is changed.
- [ ] Merge preview lists the workers that could not be linked to a person, and the contact picker writes `incoming\employee-map.csv`.
- [ ] Apply refuses while the Hub is running, and says so in plain words.
- [ ] Apply refuses while Access has the database file open, and says so in plain words.
- [ ] Follow-up keys asks for administrator rights before it shows the two fields.
- [ ] Follow-up keys never shows a saved key value.
- [ ] Saving the keys keeps the old file as `hub.env.bak`.
- [ ] The window looks right in Windows light theme and in Windows dark theme (text readable, buttons and bars visible).
- [ ] On a PC without WebView2, the plain window still runs the update.
