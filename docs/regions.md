# Which region to choose

MG runs several separate iSMART servers, and your account exists only on the one for your country. Pick the region that covers the country where the account was made. On the wrong one, login fails with "The account is not registered".

This list comes from MG's own country lookup, the one the iSMART app uses before you sign in (December 2026).

| Region in the form | Countries |
|---|---|
| **Europe, including the UK** | Albania, Austria, Belgium, Bosnia and Herzegovina, Bulgaria, Croatia, Cyprus, Czechia, Denmark, Estonia, Faroe Islands, Finland, France, Germany, Greece, Hungary, Iceland, Ireland, Italy, Latvia, Lithuania, Luxembourg, Malta, Moldova, Monaco, Montenegro, Netherlands, North Macedonia, Norway, Poland, Portugal, Romania, Serbia, Slovakia, Slovenia, Spain, Sweden, Switzerland, UK, Ukraine |
| **Rest of World (European server)** | Belarus, Benin, Cambodia, Ghana, Hong Kong, Ivory Coast, Kazakhstan, Libya, Malaysia, Nepal, Nigeria, Pakistan, Philippines, Russia, Singapore, Tajikistan, Togo, Tunisia, Uzbekistan, Vietnam |
| **Australia and New Zealand** | Australia, New Zealand |
| **Brazil, Latin America and the Caribbean** | Argentina, Aruba, Bolivia, Brazil, Chile, Colombia, Costa Rica, Curaçao, Ecuador, Guatemala, Haiti, Jamaica, Panama, Paraguay, Peru, Trinidad and Tobago, Uruguay, Venezuela |
| **Mexico** *(new in 2.0.1-beta11)* | Mexico |
| **Middle East and North Africa** *(new in 2.0.1-beta11)* | Algeria, Bahrain, Iraq, Jordan, Kuwait, Lebanon, Morocco, Oman, Palestinian territories, Qatar, Saudi Arabia, United Arab Emirates |
| **Southern and East Africa** *(new in 2.0.1-beta11)* | Angola, Botswana, Burundi, Comoros, Democratic Republic of the Congo, Eswatini, Gabon, Lesotho, Madagascar, Malawi, Mauritius, Mozambique, Namibia, Republic of the Congo, Rwanda, Seychelles, South Africa, Tanzania, Uganda, Zambia, Zimbabwe |
| **Indonesia** *(new in 2.0.1-beta11)* | Indonesia |
| **Israel** | Israel |
| **Turkey** | Türkiye |
| **India** | India (a different MG system, see [MG India](india.md)) |

Europe and Rest of World use the same server, so either works for both lists.

**The four new regions** use the addresses MG gives for those countries, but nobody has logged in through them with the integration yet. If you try one, please [open an issue](https://github.com/townsmcp/mg-saic-ha/issues) and say whether it worked.

**Thailand:** in the list, but login doesn't work yet. The Thai app signs in differently (#217).

**China:** in the list, but cars sold in mainland China use a separate SAIC system that the integration can't reach.

**Not listed, or MG has moved your country?** Choose **Custom** and enter the server address, region code and tenant ID yourself. Known addresses are collected in the [SAIC iSmart API community URI database](https://github.com/orgs/SAIC-iSmart-API/discussions/8).

Push notifications don't work on every server. See [Which MG servers](push.md#which-mg-servers).
