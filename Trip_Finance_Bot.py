import os
import re
import sys
import json
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ConversationHandler,
    MessageHandler,
    TypeHandler,
    ApplicationHandlerStop,
    filters,
    ContextTypes)
import gspread
from dotenv import load_dotenv
from datetime import datetime
from decimal import Decimal, InvalidOperation

#Log to the console (on the server, journalctl shows it). httpx logs each poll, so show only its warnings.
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)


#Settings:
#All settings come from the .env file next to this script. See .env.example for each value.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

#Stop the bot with a clear message if a necessary value is missing
REQUIRED_SETTINGS = ["Telegram_API_Key", "Excel_link", "Google_Key_File"]
missing = [name for name in REQUIRED_SETTINGS if not os.getenv(name, "").strip()]
if missing:
    sys.exit("Error: these values are missing in .env: " + ", ".join(missing) + ". See .env.example.")

Telegram_API_Key = os.getenv('Telegram_API_Key').strip()
Excel_link = os.getenv('Excel_link').strip()                                    #link to the googlesheet. The bot also opens the sheet with it.
Worksheet_Name = os.getenv('Worksheet_Name', '').strip()                        #optional, the name of the default tab. Empty: the first tab.

#Path of the Google service account key file. A relative path starts from the folder of this script.
Google_Key_File = os.path.join(BASE_DIR, os.getenv('Google_Key_File').strip())
if not os.path.isfile(Google_Key_File):
    sys.exit("Error: Google_Key_File " + Google_Key_File + " does not exist.")

#User IDs and group IDs that can use the bot, from .env. Example: Allowed_IDs=123456789,-1001234567890
#A user ID is a positive number. A group ID is a negative number.
#If Allowed_IDs is empty, the bot ignores all users.
try:
    ALLOWED_IDS = {int(i) for i in os.getenv('Allowed_IDs', '').split(',') if i.strip()}
except ValueError:
    sys.exit("Error: Allowed_IDs in .env must be numbers with commas between them, for example 123456789,-1001234567890")


#Google Sheet connection:
gc = gspread.service_account(filename=Google_Key_File)
try:
    spreadsheet = gc.open_by_url(Excel_link)
    default_sheet = spreadsheet.worksheet(Worksheet_Name) if Worksheet_Name else spreadsheet.sheet1
except gspread.exceptions.NoValidUrlKeyFound:
    sys.exit("Error: Excel_link in .env is not a googlesheet link. Copy the link from the address bar of the sheet.")
except (gspread.exceptions.SpreadsheetNotFound, PermissionError):
    with open(Google_Key_File) as key_file:
        client_email = json.load(key_file).get("client_email", "the client_email in the key file")
    sys.exit("Error: the bot cannot open the googlesheet. Share the sheet with " + client_email + " as Editor.")
except gspread.exceptions.WorksheetNotFound:
    sys.exit("Error: the googlesheet has no tab with the name " + Worksheet_Name + " (Worksheet_Name in .env).")

#Each tab of the googlesheet is one currency, for example a tab "SGD" and a tab "EUR".
#Each user chooses a tab with /Sheet. A user who did not choose a tab uses the default tab.
#The bot keeps the ID of the tab, not the name, so a tab can get a new name.
DEFAULT_SHEET_ID = default_sheet.id

NO_SHEET = "Your tab is not in the googlesheet any more. Send /Sheet to choose a tab."


#states for telegram commands
MENU, DEDUCT, DEPOSIT, UNDO = range(4)

#/Deduct, /Deposit and /Undo wait for an answer. If the answer does not come in this time, the bot cancels the command.
#Then a forgotten /Undo cannot make the bot reply to each message of the user.
PENDING_TIMEOUT_MINUTES = 10

#Rows 1 to 5 of the sheet are the header. Entries start from row 6.
HEADER_ROWS = 5


#Command Functions:

#Deduct function, used to deduct money from excel (-)
#gets receipt from user via telegram bot
async def Deduct_function(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await Receipt_function(update, context, -1, "/Deduct")

#Deposit function, used to add money into excel (+), similar to Deduct function
async def Deposit_function(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await Receipt_function(update, context, 1, "/Deposit")

#Receipt function, used by Deduct_function and Deposit_function
#sign is -1 for deduct and 1 for deposit
#The receipt goes to the tab that /Deduct or /Deposit named, even if the user chose another tab after that
async def Receipt_function(update: Update, context, sign, command) -> int:
    sheet = Sheet_By_ID(context.user_data.get("receipt_sheet_id"))
    Clear_Pending(context)                                                      #the receipt is the answer, so /Deduct or /Deposit is not pending any more
    if sheet is None:
        await update.message.reply_text(NO_SHEET + "\n\nNothing is added.")
        return MENU
    row, error = Make_Row(update.message.text, sheet.row_values(2), sign)       #match each name on the receipt to its column in row 2
    if error:
        await update.message.reply_text(error + "\n\nNothing is added. Correct the receipt and send " + command + " again.")
        return MENU
    Update_Sheet(sheet, row)
    reply = Balance_function(sheet)                                             #Send the balance after updating to excel sheet
    await update.message.reply_text(reply)
    return MENU                                                                 #return to menu

#Balance function, to tell user the amount of money in a tab of excel
def Balance_function(sheet):
    names_row = sheet.row_values(2)                                                         #retrieve the values from rows 2 and 3 of excel
    values_row = sheet.row_values(3)

    reply_string = "Balance (" + sheet.title + ")\n"                                        #Reply string will look like:
    n = len(values_row)                                                                     #Balance (SGD)
    for i in range(2,n-1):                                                                  #Person 1 : "Amount"
        reply_string = reply_string + names_row[i] + " : " + values_row[i] + "\n"           #Person x : "Amount"
                                                                                            #
    reply_string = reply_string + "\n" + names_row[n-1] + " : " + values_row[n-1]           #Total : "Amount"

    return reply_string


#Misc functions:

#Name_Key function makes a name easy to compare: no spaces and no upper case
#"Person 1" and "person1" both become "person1"
def Name_Key(name):
    return "".join(name.split()).casefold()


#Make_Row function converts the receipt into a row for the sheet
#Receipt: an optional event line, then the amount lines, in any order. An amount line can be:
#   "Name : amount"           the amount for one person
#   "All : amount"            the amount is split evenly between all the people in row 2
#   "Name, Name : amount"     the amount is split evenly between these people only
#A person can be on many split lines, but on only one "Name : amount" line. The amounts of a person are added together.
#If the first line is an amount line or the "total" line, the receipt has no event and the event cell stays empty
#Each amount goes to the column of that name in row 2. A person who is not on the receipt gets 0.
#The "total" line is not necessary. The bot ignores it and calculates the total.
#Returns (row, None) if the receipt is correct, or (None, error message) if not
def Make_Row(message, names_row, sign):
    names = names_row[2:-1]                                                     #row 2 is: "Names:", "", person 1 ... person x, "Total"
    columns = {}
    for i, name in enumerate(names):
        if Name_Key(name) in columns:
            return None, 'The name "' + name + '" is in row 2 of the sheet two times.'
        if Name_Key(name):
            columns[Name_Key(name)] = i

    lines = [line.strip() for line in message.splitlines() if line.strip()]     #ignore empty lines
    if not lines:
        return None, "The receipt is empty."

    first_name = lines[0].rsplit(":", 1)[0] if ":" in lines[0] else None
    if first_name is not None and (Name_Key(first_name) == "total" or Line_People(first_name, columns, names)[1] is None):
        event = ""                                                              #first line is an amount line: no event
        person_lines = lines
    else:                                                                       #first line is the event
        event = lines[0]
        person_lines = lines[1:]

    amounts = [Decimal(0)] * len(names)
    found = set()                                                               #people with a "Name : amount" line
    amount_lines = 0
    for line in person_lines:
        if ":" not in line:
            return None, 'The line "' + line + '" has no ":". Write each line as Name : amount.'
        name, amount = line.rsplit(":", 1)
        name, amount = name.strip(), amount.strip()
        if Name_Key(name) == "total":
            continue
        people, error = Line_People(name, columns, names)
        if error:
            return None, error
        value = Parse_Amount(amount)
        if value is None:
            return None, 'The amount for ' + name + ' is "' + amount + '". Write a number with not more than 2 decimal places, for example 12 or 12.50.'
        if len(people) == 1 and "," not in name and Name_Key(name) != "all":   #"Name : amount" line
            if people[0] in found:
                return None, '"' + name + '" has two "Name : amount" lines on the receipt.'
            found.add(people[0])
        for column, share in zip(people, Split_Amount(value, len(people))):
            amounts[column] += share * sign
        amount_lines += 1

    if amount_lines == 0:
        return None, "The receipt has no Name : amount lines."

    date = datetime.today().strftime('%d/%m/%Y')
    total = sum(amounts)                                                        #Decimal sum is exact: 0.10 + 0.20 = 0.30
    return [date, event] + [To_Number(a) for a in amounts] + [To_Number(total)], None


#Line_People function finds the people of an amount line from the text before the ":"
#"All" is all the people in row 2 (if nobody in row 2 has the name "All")
#"Name, Name" is these people. "Name" is one person.
#Returns (list of column numbers in the order of row 2, None), or (None, error message)
def Line_People(text, columns, names):
    if Name_Key(text) == "all" and "all" not in columns:
        return sorted(columns.values()), None
    people = []
    for name in text.split(","):
        key = Name_Key(name)
        if key not in columns:
            return None, '"' + name.strip() + '" is not a name in the sheet. The names are: ' + ", ".join(names)
        if columns[key] in people:
            return None, '"' + name.strip() + '" is two times on the line "' + text.strip() + '".'
        people.append(columns[key])
    return sorted(people), None


#Split_Amount function splits an amount evenly between a number of people
#The shares are in cents, so they always add up to the amount exactly
#If the cents do not split evenly, the first people (in the order of row 2) pay 1 cent more
#Example: 10 between 3 people is 3.34, 3.33, 3.33
def Split_Amount(value, count):
    cents = int(value * 100)                                                    #exact, because the amount has not more than 2 decimal places
    sign = -1 if cents < 0 else 1
    base, extra = divmod(abs(cents), count)
    return [Decimal(sign * (base + (1 if i < extra else 0))) / 100 for i in range(count)]


#Parse_Amount function converts the amount text into a Decimal
#Returns None if the text is not a number or has more than 2 decimal places
#Decimal keeps money exact. A float can make 0.1 + 0.2 = 0.30000000000000004
def Parse_Amount(text):
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite() or value.as_tuple().exponent < -2:                 #stop "nan", "inf" and "12.345"
        return None
    return value


#To_Number function converts a Decimal into a number that the sheet accepts
#Whole numbers stay int (12), other numbers become float (12.5)
def To_Number(value):
    if value == value.to_integral_value():
        return int(value)
    return float(value)

#Appended_Row function gets the row number from the append_row response
#updatedRange looks like "Sheet1!A7:I7" or "'Sheet 1'!A7:I7"
def Appended_Row(response):
    updated_range = response["updates"]["updatedRange"]
    first_cell = updated_range.rsplit("!", 1)[-1].split(":")[0]                 #"A7"
    return int(re.sub(r"[^0-9]", "", first_cell))                               #7

#Update_Sheet function is used to update the excel via adding new rows with values from sorted array.
def Update_Sheet(sheet, update_array):
    response = sheet.append_row(update_array)                                   #Append to the lowest row, signifying latest event
    last_row = Appended_Row(response)                                           #Row that append_row wrote to (row_count is the grid size, not the last row with data)
    pre_row = last_row - 1

    #Check if date is different from last entry, change cell colour if different
    #to easily differentiate days
    if (sheet.cell(last_row, 1).value) != (sheet.cell(pre_row, 1).value):
        sheet.format('A'+ str(last_row),{"backgroundColor":{"red":0/255, "blue":255/255, "green":255/255}})
    else:
        sheet.format('A'+ str(last_row),{"backgroundColor":{"red":255/255, "blue":255/255, "green":255/255}})


    #To add borders to newly appended cell in excel
    sheet.format(str(last_row),{"borders":{
        "top": {"style" : "SOLID"},
        "bottom": {"style" : "SOLID"},
        "left": {"style" : "SOLID"},
        "right": {"style" : "SOLID"},
    }})


#Last_Entry_Row function gets the row number of the last entry
#Each entry has a date in column A, so the last row with a value in column A is the last entry
#Returns 0 if the sheet has no entries
def Last_Entry_Row(sheet):
    last_row = len(sheet.col_values(1))                                         #col_values stops at the last cell with a value
    if last_row <= HEADER_ROWS:
        return 0
    return last_row


#Sheet (tab) functions:

#Sheet_By_ID function gets a tab of the googlesheet from its ID
#Returns None if the googlesheet has no tab with this ID (for example, somebody deleted the tab)
def Sheet_By_ID(sheet_id):
    if sheet_id is None:
        return None
    try:
        return spreadsheet.get_worksheet_by_id(sheet_id)
    except gspread.exceptions.WorksheetNotFound:
        return None

#Current_Sheet function gets the tab that the user chose with /Sheet
#A user who did not choose a tab gets the default tab (Worksheet_Name in .env)
#If the chosen tab was deleted, it returns None. The bot does not go back to the default tab,
#because then a receipt could go to the wrong currency without the user knowing.
def Current_Sheet(context):
    return Sheet_By_ID(context.user_data.get("sheet_id", DEFAULT_SHEET_ID))

#Sheet_Layout_Error function checks that a tab has the template layout
#Row 2 must be: "Names:", "", person 1 ... person x, "Total"
#This stops a user from choosing a tab that is not a wallet, for example a summary tab
#Returns None if the layout is correct, or an error message if not
def Sheet_Layout_Error(sheet):
    names_row = sheet.row_values(2)
    if len(names_row) < 4 or Name_Key(names_row[-1]) != "total":
        return ('The tab "' + sheet.title + '" is not a wallet tab. Row 2 must have the names from column C, '
                'and the last cell must be "Total". Copy the template tab to make a new currency.')
    return None

#Select_Sheet function makes a tab the sheet of the user, after it checks the layout
#Returns the reply for the user: the new tab and its balance, or the error
def Select_Sheet(update: Update, context, sheet):
    error = Sheet_Layout_Error(sheet)
    if error:
        return error + "\n\nYour tab did not change."
    context.user_data["sheet_id"] = sheet.id
    name = update.effective_user.first_name if update.effective_user else "you"
    return "Tab for " + name + ": " + sheet.title + "\n\n" + Balance_function(sheet)


#Pending command functions:

#The keys in user_data of a command that waits for an answer
#"pending" is the name of the command, for example "/Deduct"
PENDING_KEYS = ["pending", "receipt_sheet_id", "undo_sheet_id", "undo_row", "undo_values"]

#Clear_Pending function removes the pending command of the user
#Returns the name of the command that was pending, or None
def Clear_Pending(context):
    pending = context.user_data.get("pending")
    for key in PENDING_KEYS:
        context.user_data.pop(key, None)
    return pending

#Menu_Command function makes a command that a user can send at any time, without /Menu
#If the user has a pending command (for example /Deduct without the receipt), the new command cancels it
def Menu_Command(callback):
    async def run(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        cancelled = Clear_Pending(context)
        if cancelled:
            await update.message.reply_text("Your " + cancelled + " is cancelled.")
        return await callback(update, context)
    return run

#Timeout function, runs when a user does not answer for PENDING_TIMEOUT_MINUTES
#It tells the user only if a command was waiting for an answer
async def Timeout(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cancelled = Clear_Pending(context)
    if cancelled and update.effective_message:
        await update.effective_message.reply_text(
            "Your " + cancelled + " is cancelled, because there was no answer for "
            + str(PENDING_TIMEOUT_MINUTES) + " minutes. Send " + cancelled + " again.")


#Access check:

#Block_Others function runs before all other handlers
#It stops all updates that do not come from an allowed user or an allowed group
#The first time it stops an update from a chat, it writes the chat ID in the log,
#so that you can copy the ID into Allowed_IDs (journalctl -u tripbot | grep "not allowed")
LOGGED_CHATS = set()

async def Block_Others(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat = update.effective_chat
    user = update.effective_user
    if (chat and chat.id in ALLOWED_IDS) or (user and user.id in ALLOWED_IDS):
        return                                                                  #allowed, continue to the other handlers
    if chat and chat.id not in LOGGED_CHATS:
        LOGGED_CHATS.add(chat.id)
        logging.info('Chat not allowed: "%s" (%s), ID %s. To allow it, add %s to Allowed_IDs in .env',
                     chat.title or chat.full_name, chat.type, chat.id, chat.id)
    raise ApplicationHandlerStop                                                #not allowed, ignore the update


#Commands:

#Menu command, when user enters /Menu, bot will send the menu message
#/start does the same, because the Start button of Telegram sends /start
async def Menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sheet = Current_Sheet(context)
    await update.message.reply_text(
                    "Tab: " + (sheet.title if sheet else "none, send /Sheet") + "\n\n"
                    "Menu:\n"
                    "/Deduct - Deduct from wallet\n\n"
                    "/Deposit - Deposit to wallet\n\n"
                    "/Balance - Check wallet balance\n\n"
                    "/Sheet - Choose the tab (currency)\n\n"
                    "/Excel - Open Excel\n\n"
                    "/Undo - Delete the last entry\n\n"
                    "/End - Cancel the current command")
    return MENU                                                                 #return back to menu state

#Deduct command, when user enters /Deduct, bot will ask for receipt
async def Deduct(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await Ask_Receipt(update, context, DEDUCT, "/Deduct")               #receive receipt from user and go to DEDUCT state

#Deposit command, when user enters /Deposit, bot will ask for receipt
async def Deposit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    return await Ask_Receipt(update, context, DEPOSIT, "/Deposit")             #receive receipt and go to DEPOSIT state

#Ask_Receipt function, used by Deduct and Deposit
#It names the tab in the question and keeps the tab, so that the receipt goes to that tab
async def Ask_Receipt(update: Update, context, state, command) -> int:
    sheet = Current_Sheet(context)
    if sheet is None:
        await update.message.reply_text(NO_SHEET)
        return MENU
    context.user_data["pending"] = command
    context.user_data["receipt_sheet_id"] = sheet.id
    await update.message.reply_text("Please send the receipt for " + sheet.title)
    return state

#Balance command, when user enters /Balance, bot will run Balance_function
async def Balance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sheet = Current_Sheet(context)
    reply = Balance_function(sheet) if sheet else NO_SHEET
    await update.message.reply_text(str(reply))
    return MENU                                                                 #bot replies with balance of excel and return to MENU state

#Excel command, when user enters /Excel, bot will reply with excel link
#The link opens the tab of the user (#gid= is the ID of the tab)
async def Excel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sheet = Current_Sheet(context)
    await update.message.reply_text(spreadsheet.url + "/edit#gid=" + str(sheet.id) if sheet else Excel_link)
    return MENU                                                                 #return to MENU state

#Sheet command, when user enters /Sheet, bot will show a button for each tab of the googlesheet
#The user who presses a button gets that tab. Each user has their own tab.
#"/Sheet EUR" chooses the tab EUR at once, with no buttons
async def Sheet(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sheets = spreadsheet.worksheets()

    if context.args:
        name = " ".join(context.args).strip().casefold()
        matches = [s for s in sheets if s.title.strip().casefold() == name]
        if not matches:
            await update.message.reply_text('There is no tab "' + " ".join(context.args) + '". The tabs are: '
                                            + ", ".join(s.title for s in sheets))
            return MENU
        await update.message.reply_text(Select_Sheet(update, context, matches[0]))
        return MENU

    current_id = context.user_data.get("sheet_id", DEFAULT_SHEET_ID)
    current = next((s.title for s in sheets if s.id == current_id), "none")
    buttons = [[InlineKeyboardButton(("✅ " if s.id == current_id else "") + s.title,
                                     callback_data="sheet:" + str(s.id))] for s in sheets]
    await update.message.reply_text("Your tab: " + current + "\nChoose a tab:",
                                    reply_markup=InlineKeyboardMarkup(buttons))
    return MENU

#Sheet_Button function, runs when a user presses a tab button from /Sheet
#The tab ID is in the button data: "sheet:<ID>"
async def Sheet_Button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    sheet = Sheet_By_ID(int(query.data.split(":", 1)[1]))
    if sheet is None:
        await query.answer("This tab is not in the googlesheet any more. Send /Sheet again.", show_alert=True)
        return
    await query.answer()
    await query.edit_message_text(Select_Sheet(update, context, sheet))         #the reply replaces the buttons

#Undo command, when user enters /Undo, bot will show the last entry and ask for confirmation
async def Undo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sheet = Current_Sheet(context)
    if sheet is None:
        await update.message.reply_text(NO_SHEET)
        return MENU
    row = Last_Entry_Row(sheet)
    if row == 0:
        await update.message.reply_text("There is no entry to delete in " + sheet.title)
        return MENU

    values = sheet.row_values(row)
    context.user_data["pending"] = "/Undo"
    context.user_data["undo_sheet_id"] = sheet.id                              #keep the tab, the row and its values to check them again before the delete
    context.user_data["undo_row"] = row
    context.user_data["undo_values"] = values
    await update.message.reply_text(
                    "Delete this entry from " + sheet.title + "?\n"
                    + " | ".join(values) + "\n\n"
                    "/Yes - Delete\n"
                    "/No - Keep")
    return UNDO                                                                 #wait for /Yes or /No

#Yes command, deletes the entry that /Undo showed
async def Undo_Yes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    sheet = Sheet_By_ID(context.user_data.get("undo_sheet_id"))
    row = context.user_data.get("undo_row", 0)
    values = context.user_data.get("undo_values")
    Clear_Pending(context)

    #Another user can add an entry after /Undo. Delete only if the last entry did not change.
    if sheet is None or row == 0 or Last_Entry_Row(sheet) != row or sheet.row_values(row) != values:
        await update.message.reply_text("The sheet changed. Nothing is deleted. Send /Undo again.")
        return MENU

    sheet.delete_rows(row)
    await update.message.reply_text("Entry deleted\n\n" + Balance_function(sheet))
    return MENU

#No command, keeps the entry
async def Undo_No(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    Clear_Pending(context)
    await update.message.reply_text("Nothing is deleted")
    return MENU

#In UNDO state, any other message cancels the /Undo
#The bot replies one time only, so that it does not reply to each message of the user in a group
async def Undo_Other(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    Clear_Pending(context)
    await update.message.reply_text("Your /Undo is cancelled. Nothing is deleted. To delete the entry, send /Undo and then /Yes.")
    return MENU

#End command, when user enters /End, bot cancels the pending command (Menu_Command does this) and ends the conversation
async def End(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("End")
    return ConversationHandler.END                                              #ends conversation handler

#Main function, conducts polling and setting of states
def main():
    app = Application.builder().token(Telegram_API_Key). build()                #creation of telegram bot
    
    #The menu commands work in every state, also without /Menu, so each user can send a command at any time.
    #A new command cancels a pending /Deduct, /Deposit or /Undo of the same user (see Menu_Command).
    menu_commands = [CommandHandler(name, Menu_Command(callback)) for name, callback in [
        ("Menu", Menu), ("start", Menu), ("Deduct", Deduct), ("Deposit", Deposit), ("Balance", Balance),
        ("Excel", Excel), ("Undo", Undo), ("Sheet", Sheet), ("End", End)]]

    #Each user has their own conversation in each chat (per_chat and per_user are on by default),
    #so the receipt of one user never goes to the /Deduct of another user
    conv_handler = ConversationHandler(
        entry_points=menu_commands,                                             #any menu command starts the conversation
        states={
            MENU: menu_commands,                                                #MENU state, determine which command user input
            DEDUCT: [MessageHandler(filters.TEXT & ~filters.COMMAND, Deduct_function)],                                     #DEDUCT state, retrieve user's receipt and send to Deduct_function
            DEPOSIT: [MessageHandler(filters.TEXT & ~filters.COMMAND, Deposit_function)],                                   #DEPOSIT function, similar to DEDUCT state
            UNDO: [CommandHandler("Yes", Undo_Yes), CommandHandler("No", Undo_No),                                          #UNDO state, wait for confirmation before the delete
                   MessageHandler(filters.TEXT & ~filters.COMMAND, Undo_Other)],
            ConversationHandler.TIMEOUT: [TypeHandler(Update, Timeout)],        #runs when the user does not answer in time
        },
        fallbacks=menu_commands,                                                #a menu command in DEDUCT, DEPOSIT or UNDO state cancels the pending command and runs
        conversation_timeout=PENDING_TIMEOUT_MINUTES * 60,
    )

    if not ALLOWED_IDS:
        logging.warning("Allowed_IDs is empty in .env, so the bot ignores all users")
    app.add_handler(TypeHandler(Update, Block_Others), group=-1)                 #access check runs before conv_handler (group 0)
    app.add_handler(conv_handler)
    app.add_handler(CallbackQueryHandler(Sheet_Button, pattern=r"^sheet:-?\d+$"))  #tab buttons from /Sheet. Outside conv_handler, so a button works in every state

    app.run_polling()                                                           #Polling of telegram bot

if __name__ == '__main__':
    main()
