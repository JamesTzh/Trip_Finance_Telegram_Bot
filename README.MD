<!-- PROJECT LOGO -->
<br />
<div align="center">
<h3 align="center">Trip Finance Telegram Bot</h3>

  <p align="center">
    Easily manage your group finance during a trip!
    <br />
  </p>
</div>



<!-- TABLE OF CONTENTS -->
<details>
  <summary>Table of Contents</summary>
  <ol>
    <li>
      <a href="#about-the-project">About The Project</a>
    </li>
    <li>
      <a href="#getting-started">Getting Started</a>
      <ul>
        <li><a href="#prerequisites">Prerequisites</a></li>
      </ul>
    </li>
    <li><a href="#how-it-works">How It Works</a></li>
    <li><a href="#deployment-on-amazon-lightsail">Deployment on Amazon Lightsail</a></li>
  </ol>
</details>



<!-- ABOUT THE PROJECT -->
## About The Project

I was in charge of managing my group's finance during an oversea trip. I faced difficulties with tabulating how much each person spent and having to update the finance googlesheet.
I built this bot to streamline the process and made the googlesheet update automatically.
<p align="right">(<a href="#readme-top">back to top</a>)</p>


<!-- GETTING STARTED -->
## Getting Started

Here is how the code works:

### Prerequisites

The project uses python-telegram-bot, gspread and python-dotenv. Install them with:

```sh
pip install -r requirements.txt
```

You also need:
* A Telegram bot token from BotFather.
* A Google service account key file (JSON). In the Google Cloud console, turn on the Google Sheets API, make a service account and add a JSON key. Share the googlesheet with the `client_email` in the key file, as Editor.

### .env file

The bot reads all its settings from a `.env` file next to `Trip_Finance_Bot.py`. Copy `.env.example` to `.env` and put your values in it:

| Value | Necessary | Description |
|---|---|---|
| `Telegram_API_Key` | Yes | Bot token from BotFather (`/mybots` > your bot > API Token). |
| `Excel_link` | Yes | Link to the googlesheet. The bot opens the sheet with this link, and `/Excel` sends it. |
| `Google_Key_File` | Yes | Path of the service account key file. A relative path starts from the folder of `Trip_Finance_Bot.py`. |
| `Worksheet_Name` | No | Name of the default tab in the googlesheet. A user who did not choose a tab with `/Sheet` uses this tab. If empty, the bot uses the first tab. |
| `Allowed_IDs` | No | User IDs and group IDs that can use the bot, with commas between them. A user ID is a positive number. A group ID is a negative number. If empty, nobody can use the bot. |

If a necessary value is missing or not correct, the bot stops at start and shows the problem.

Do not commit `.env` or the key file. `.gitignore` keeps them out of Git.

To use the bot in a group, send `/setprivacy` to BotFather and select **Disable**. If privacy mode is on, the bot does not get the receipt messages in the group.

To let everybody in a group use the bot, add the group ID to `Allowed_IDs`. If only your user ID is in `Allowed_IDs`, the bot answers only you. To find the group ID, ask somebody else in the group to send `/Menu`, then look in the log of the bot:
```sh
journalctl -u tripbot | grep "not allowed"
```
The log shows the ID of each chat that the bot ignored, for example `ID -1001234567890`. Copy the full number, with the minus sign, into `Allowed_IDs`, then restart the bot.

### Run the bot

```sh
python Trip_Finance_Bot.py
```

Run the bot in only one place at a time. If two copies use the same token, Telegram gives a `Conflict` error.

<!-- How it works -->
## How it works

* Telegram bot sends a menu message when prompted with the `/Menu` command. You do not need `/Menu` before the other commands: each user can send any command at any time. `/start` also shows the menu, because the Start button of Telegram sends it.

  ![alt text][Menu]

* /Deduct:
    Sends a receipt to telegram bot and it will deduct the amount from each person's column in googlesheet
* /Deposit:
    Sends a receipt to telegram bot and it will add the amount from each person's column in googlesheet
* /Balance:
    Bot will send the balance of each person from googlesheet
* /Sheet:
    Bot shows a button for each tab of the googlesheet. Press a button to use that tab. Each tab is one currency (see [Currencies](#currencies)). You can also send `/Sheet EUR` to choose the tab EUR at once.
* /Excel:
    Bot sends the googlesheet link. The link opens your tab.
* /Undo:
    Bot shows the last entry in your tab and asks for confirmation. Send /Yes to delete the row or /No to keep it. If another user adds an entry before you send /Yes, the bot deletes nothing. To remove an older entry, delete its row in googlesheet.
* /End:
    Cancels your current command, for example a `/Deduct` without the receipt.

  Commands that wait for an answer:
  * `/Deduct` and `/Deposit` wait for the receipt. `/Undo` waits for `/Yes` or `/No`.
  * Each user has their own commands. If you send `/Deduct` and somebody else sends a message, the bot does not take their message as your receipt.
  * If you do not answer in 10 minutes, the bot cancels the command and tells you. Change `PENDING_TIMEOUT_MINUTES` in `Trip_Finance_Bot.py` to use another time.
  * If you send another command before you answer, the bot cancels the first command.
  * After `/Undo`, any message that is not `/Yes` or `/No` cancels the `/Undo`. Nothing is deleted.

* Receipt example

  ![alt text][ReceiptExample]

  Receipt rules:
  * The first line is the event. The event is optional. If the first line is a `Name : amount` line, the event cell in the googlesheet stays empty.
  * Write one `Name : amount` line for each person. The bot finds the column of each name in row 2 of the googlesheet, so the lines can be in any order.
  * The name match ignores spaces and upper case. `Person 1`, `person1` and `PERSON1` all match `Person1`.
  * A person who is not on the receipt gets 0.
  * The `total` line is not necessary. The bot calculates the total.
  * An amount can have not more than 2 decimal places, for example `12` or `12.50`. Use a dot, not a comma. Do not write a currency sign.
  * If a name is not in row 2, a person has two `Name : amount` lines, or an amount is not correct, the bot adds nothing and tells you the error.

  Split a bill evenly:
  * `All : 60` splits 60 evenly between all the people in row 2.
  * `Person1, Person2 : 25` splits 25 evenly between these people only.
  * You can use split lines and `Name : amount` lines on the same receipt. The amounts of a person are added together. Example: everybody shares a 30 bill, and Person3 also had a 4.50 drink:
    ```
    Bar
    All : 30
    Person3 : 4.50
    ```
  * If the cents do not split evenly, the first people in row 2 pay 1 cent more. 10 between 3 people is 3.34, 3.33 and 3.33. The total is always the bill amount.
  * If somebody in row 2 has the name `All`, `All : amount` is the amount for that person, not a split.

* Googlesheet:

  New receipt will be added onto a new row from row 6 onwards.
![alt text][Googlesheet]

### Currencies

Use one tab of the googlesheet for each currency, for example a tab `SGD` and a tab `EUR`. To make a new currency, copy the template tab (right-click the tab > Duplicate) and give it the name of the currency.

* Each user chooses their own tab with `/Sheet`. If you choose `EUR`, the tab of the other users does not change.
* A user who did not choose a tab uses the default tab (`Worksheet_Name` in `.env`, or the first tab).
* `/Deduct` and `/Deposit` name the tab in the question, for example "Please send the receipt for EUR". The receipt goes to that tab.
* `/Balance` shows the balance of your tab only.
* The bot accepts only tabs with the template layout: names in row 2 from column C, and `Total` in the last cell of row 2. Other tabs, for example a summary tab, can be in the googlesheet, but you cannot choose them.
* The bot keeps your choice until it restarts. After a restart, every user is on the default tab again.
* If somebody deletes your tab, the bot does not go back to the default tab. It asks you to send `/Sheet`.


<p align="right">(<a href="#readme-top">back to top</a>)</p>


<!-- DEPLOYMENT -->
## Deployment on Amazon Lightsail

Run the bot on a small server, so that your computer does not need to stay on.

1. In the Lightsail console, make an instance. Select **Linux/Unix** and **Ubuntu**. Select a plan with a public IPv4 address. An IPv6-only plan cannot get the code from GitHub.
2. Connect to the instance with the browser SSH button. The default user is `ubuntu`.
3. Install Python and get the code:
   ```sh
   sudo apt update && sudo apt install -y python3-venv git
   git clone https://github.com/JamesTzh/Trip_Finance_Telegram_Bot.git ~/tripbot
   cd ~/tripbot && python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
   ```
4. Put `.env` and the key file in `~/tripbot`. They are not in Git. From your computer (use the SSH key from the Lightsail console):
   ```sh
   scp -i <lightsail-key.pem> .env service_account.json ubuntu@<instance-ip>:~/tripbot/
   ```
   Then protect them on the server:
   ```sh
   chmod 600 ~/tripbot/.env ~/tripbot/service_account.json
   ```
5. Set the time zone of the server to the time zone of the trip. The bot uses the server time for the date of each entry, and Lightsail uses UTC by default:
   ```sh
   sudo timedatectl set-timezone Europe/Paris
   ```
   To see the names of the time zones, run `timedatectl list-timezones`.
6. Do a test run. If a value in `.env` is not correct, the bot shows the problem. Stop the bot with Ctrl+C:
   ```sh
   cd ~/tripbot && ./venv/bin/python Trip_Finance_Bot.py
   ```
7. Install the service, so that the bot starts when the server starts and starts again after a crash:
   ```sh
   sudo cp ~/tripbot/deploy/tripbot.service /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now tripbot
   ```
8. Look at the log:
   ```sh
   journalctl -u tripbot -f
   ```

To update the bot:
```sh
cd ~/tripbot && git pull && ./venv/bin/pip install -r requirements.txt && sudo systemctl restart tripbot
```

After the trip, delete the instance in the Lightsail console. A stopped instance still costs money.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

[Googlesheet]: https://github.com/JamesTzh/Trip_Finance_Telegram_Bot/blob/main/Googlesheet%20Template.png
[Menu]: https://github.com/JamesTzh/Trip_Finance_Telegram_Bot/blob/main/Menu.png
[ReceiptExample]: https://github.com/JamesTzh/Trip_Finance_Telegram_Bot/blob/main/Receipt%20Example.png
