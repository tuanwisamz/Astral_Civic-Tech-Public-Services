# User testing kit

For the students running a test session. It follows spec §9.4 and answers judge point 5: test with representative users.

**Targets:** task success ≥ 80%, SUS ≥ 70, a pothole report in under 60 s from photo to submit (spec G5).

**No personal data.** Each tester gets a code (T01, T02, ...). Write only the code on the sheets. Do not record names, faces or phone numbers. Ask for spoken consent before you start.

---

## 1. Before the session

**People.** 5 or more testers: civil engineering students or lecturers. Each tester plays the public in Task 1 and an officer in Tasks 2–5. Give half the testers the app in Bahasa Melayu and half in English. Each tester keeps one language for the whole session.

**Roles in your team.** One facilitator reads the task cards aloud and doesn't help. One observer runs the stopwatch and takes notes. Ask testers to think aloud.

**Task 1 setup (phones, live site).**
- Each tester uses their own phone, outside, standing beside a real road anywhere in Perak (near UTP is easiest). Every public road in Perak is mapped; the app refuses spots outside Perak or more than 50 m from a road.
- Open the live site over HTTPS. The camera and GPS don't work on plain http.
- Print a pothole photo for testers to photograph if there is no real pothole nearby. Tell them it's a test.
- The live site may have the AI photo check off. Then the tester picks the hazard type. That still counts as a success.
- Before each session, redeploy the live API and site from the latest code, then take a backup (`scripts/backup_db.py`). The live API must be current, or the app records no timings.

**Tasks 2–5 setup (laptop, localhost).**
- Run the app as in the README.
- Give each tester their own officer account, scoped to Perak. An admin grants the role on the Admin page.
- Each tester needs a separate account. Votes are one per person per road, so a shared account overwrites the votes.
- Have `data/raw/jurisdiction_sample_<date>.csv` open, for Task 4.

**Reading the results.** After the session, open Admin → **Reporting performance** and pick the session day. It shows the photo-to-submit time and success, by language. Admin → **Ranking feedback** shows the votes from Task 5.

---

## 2. Task cards (read aloud: English / Bahasa Melayu)

| # | English | Bahasa Melayu | Pass if | Measured by |
|---|---|---|---|---|
| 1 | Create an account and report the pothole in front of you. | Daftar akaun dan laporkan lubang jalan di hadapan anda. | Gets a reference number | App (photo to submit) and stopwatch (whole task) |
| 2 | Find the road with the highest priority in Perak Tengah. | Cari jalan dengan keutamaan tertinggi di Perak Tengah. | Opens the right road in under 90 s | Stopwatch |
| 3 | Tell us why this road ranks first. | Terangkan kenapa jalan ini di tempat pertama. | Names at least 2 parts of the score breakdown | Observer |
| 4 | Check who owns this road (give a road from the sample). Confirm or correct it. | Semak siapa pemilik jalan ini. Sahkan atau betulkan. | Saves a confirmation or correction with a source | App (Admin → Ownership checks) |
| 5 | Open the top 5 roads. For each, say whether its priority looks right. | Buka 5 jalan teratas. Bagi setiap satu, nyatakan sama ada keutamaannya nampak betul. | Votes on all 5 | App (Admin → Ranking feedback) |

Task 3 checks whether officers understand the ranking. Task 4 feeds the ownership accuracy check (judge point 3). Task 5 tests the weights against officers' judgement (judge point 4).

---

## 3. SUS questionnaire (after the tasks)

Score each item from 1 (strongly disagree) to 5 (strongly agree).

| # | English | Bahasa Melayu |
|---|---|---|
| 1 | I think that I would like to use this system frequently. | Saya rasa saya mahu menggunakan sistem ini dengan kerap. |
| 2 | I found the system unnecessarily complex. | Saya dapati sistem ini terlalu rumit tanpa sebab. |
| 3 | I thought the system was easy to use. | Saya rasa sistem ini mudah digunakan. |
| 4 | I think that I would need the support of a technical person to be able to use this system. | Saya rasa saya perlukan bantuan orang teknikal untuk menggunakan sistem ini. |
| 5 | I found the various functions in this system were well integrated. | Saya dapati pelbagai fungsi dalam sistem ini disepadukan dengan baik. |
| 6 | I thought there was too much inconsistency in this system. | Saya rasa terdapat terlalu banyak ketidakselarasan dalam sistem ini. |
| 7 | I would imagine that most people would learn to use this system very quickly. | Saya bayangkan kebanyakan orang akan belajar menggunakan sistem ini dengan cepat. |
| 8 | I found the system very cumbersome to use. | Saya dapati sistem ini sangat menyusahkan untuk digunakan. |
| 9 | I felt very confident using the system. | Saya berasa sangat yakin semasa menggunakan sistem ini. |
| 10 | I needed to learn a lot of things before I could get going with this system. | Saya perlu belajar banyak perkara sebelum boleh menggunakan sistem ini. |

**Scoring.** For items 1, 3, 5, 7 and 9, take the score minus 1. For items 2, 4, 6, 8 and 10, take 5 minus the score. Add the ten numbers and multiply by 2.5. The result is 0–100. The target is 70.

The BM wording is our translation. If your lecturer needs a validated version, use a published Malay SUS instead.

---

## 4. Results sheet

| Tester | Language | T1 time (s) | T1 pass | T2 time (s) | T2 pass | T3 pass | T4 pass | T5 votes | SUS | Comments |
|---|---|---|---|---|---|---|---|---|---|---|
| T01 | BM | | | | | | | /5 | | |
| T02 | EN | | | | | | | /5 | | |
| T03 | BM | | | | | | | /5 | | |
| T04 | EN | | | | | | | /5 | | |
| T05 | BM | | | | | | | /5 | | |

**Summary to report:**
- Task success per task (target ≥ 80%).
- Mean SUS, overall and by language (target ≥ 70).
- Median photo-to-submit time, from Admin → Reporting performance (target < 60 s).
- Agreement with the ranking, from Admin → Ranking feedback.
- The 3 problems testers hit most often, and what we changed because of them.
