# Discord AQW Verification Bot

## Overview
A Discord bot for Adventure Quest PH that automatically verifies users by scraping their AQW character pages and assigning guild-based roles.

## Features

### Verification System
- `/setup-panel-verification` slash command to create verification panel
- Interactive embed with Verify button
- Modal form to collect AQW username
- Automatic web scraping of AQW character pages
- **Multi-word guild support** - Correctly captures full guild names with spaces (e.g., "Ultra Run Express")
- **Case-insensitive guild matching** with normalized spacing (handles "CRUEL", "cRuel", "cruel", etc.)
- Role assignment based on 21 different guild mappings
- Fallback role for users not in mapped guilds (LONE ADVENTURER - ID: 1427185190978981949)
- **Verified role** (ID: 1424952278296825980) automatically assigned to all verified users
- **Unlimited verification for admins** - administrators can verify multiple times
- **Automatic nickname change** - User's server nickname changes to their AQW username upon verification
- **Verification logging** - Posts detailed embed to channel 1424962071165931622 with user info and role assigned
- SQLite database tracking to prevent duplicate verifications (except admins)
- Error handling for invalid usernames

### Item Categories System
- `/setup-all-items` slash command to create item browsing panel (Admin only)
- Interactive embed with category buttons
- Category buttons: Weapons, Helm, Armor, Cape, Ground, Seasonal
- Persistent view that works across bot restarts
- Category-specific responses when buttons are clicked

## Project Architecture
- **bot.py**: Main Discord bot implementation
- **bot.db**: SQLite database for storing verified users (auto-created on first run)
- **Discord.py**: Library for Discord API interactions
- **aiohttp + BeautifulSoup**: Web scraping for AQW character pages

## Setup Instructions

### 1. Get Discord Bot Token
1. Go to [Discord Developer Portal](https://discord.com/developers/applications)
2. Create a new Application or select existing one
3. Navigate to "Bot" section in left sidebar
4. Click "Reset Token" to reveal your bot token
5. Copy the token (you won't see it again without resetting)

### 2. Add Token to Replit Secrets
The bot requires a `DISCORD_TOKEN` environment variable with your Discord bot token.

### 3. Invite Bot to Server
1. In Discord Developer Portal, go to OAuth2 > URL Generator
2. Select scopes: `bot` and `applications.commands`
3. Select bot permissions: `Manage Roles`, `Send Messages`, `Read Messages/View Channels`
4. Copy the generated URL and open it to invite bot to your server

### 4. Run the Bot
The bot will automatically start when you run this Repl. It will:
- Initialize the SQLite database
- Sync slash commands with Discord
- Start listening for verification requests

## Guild to Role Mappings
The bot supports 21 guilds with specific role assignments:
- SCAR, THRONE, CRUEL, VANAHEIM, RESOLUTION
- Ultra Run Express, ALTER, GOAT, MISFIT, R3VENANT
- REVENANCE, LUMINARY, ELITE, HERO, VILLAIN
- DRACUL, TYRANTS, ETERNAL MONARCHS, POLEMIC, ACTIUM, CONSTELLO

Users in other guilds receive the fallback role (ID: 1427185190978981949).

## Usage
1. Admin runs `/setup-panel-verification` in desired channel
2. Users click the "Verify" button on the embed
3. Users enter their AQW username in the modal
4. Bot scrapes their AQW character page
5. Bot assigns appropriate role based on guild membership
6. Verification is stored in database to prevent duplicates

## Recent Changes
- Initial bot implementation (October 13, 2025)
- Added web scraping functionality for AQW character pages
- Implemented guild-based role assignment system
- Added SQLite database for verification tracking
- Fixed persistent view registration to ensure Verify button works after bot restarts
- Added proper type checking and error handling for guild/member verification
- **Added case-insensitive guild matching** with space normalization (October 13, 2025)
- **Implemented unlimited verification for administrators** (October 13, 2025)
- **Added automatic Verified role assignment** (ID: 1424952278296825980) for all verified users (October 13, 2025)
- **Fixed multi-word guild scraping** - Updated regex to capture full guild names with spaces (October 13, 2025)
- **Added automatic nickname change** - Users' nicknames are changed to their AQW username upon verification (October 13, 2025)
- **Added verification logging** - Verification completions are logged to channel 1424962071165931622 (October 13, 2025)
- **Added two-embed verification panel** - Panel displays welcome.gif in top embed and welcome message in bottom embed (October 13, 2025)
- **Compressed assets for Discord compatibility** - logo.png (5.2MB) and welcome.gif (5.0MB) are under Discord's 8MB limit (October 13, 2025)
- **Fixed asset deployment** - Updated .gitignore to track compressed assets in version control (October 13, 2025)
- **Updated welcome gif** - Changed verification panel to use new welcome2_1760447204238.gif (October 14, 2025)
- **Added Item Categories System** - Created /setup-all-items command with interactive category buttons (Weapons, Helm, Armor, Cape, Ground, Seasonal) (October 14, 2025)

## User Preferences
None yet.
