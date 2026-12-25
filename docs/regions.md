# Which region to choose

MG runs several separate iSMART servers, and your account exists only on the one for your country. Pick the region that covers the country where the account was made. On the wrong one, login fails with "The account is not registered".

This list comes from MG's own country lookup, the one the iSMART app uses before you sign in (December 2026). Thailand is the exception: its server comes from the Thai app itself.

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
| **Thailand** *(login changed in 2.0.1-beta12)* | Thailand |
| **India** | India (MG India has its own servers, see [MG India](india.md)) |

Europe and Rest of World use the same server, so either works for both lists.

**The four new regions** use the addresses MG gives for those countries, but nobody has logged in through them with the integration yet. If you try one, please [open an issue](https://github.com/townsmcp/mg-saic-ha/issues) and say whether it worked.

**Thailand:** login didn't work before 2.0.1-beta12, because the Thai app signs in differently (#217). From beta12 the integration signs in the way the Thai app does, copied from the app's own login (December 2026), but nobody with a Thai account has tried it yet. Choose **phone** as the login type, `+66` as the country code, and enter your mobile number with or without the leading 0. Please tell us in [#217](https://github.com/townsmcp/mg-saic-ha/issues/217) whether it works.

**China:** in the list, but cars sold in mainland China use a separate SAIC system that the integration can't reach.

**Not listed, or MG has moved your country?** Choose **Custom** and enter the server address, region code and tenant ID yourself. Known addresses are collected in the [SAIC iSmart API community URI database](https://github.com/orgs/SAIC-iSmart-API/discussions/8).

Push notifications don't work on every server. See [Which MG servers](push.md#which-mg-servers).

## Server details

You don't need these unless you use **Custom** or are helping to test a region. Every address starts with `https://` and ends with `/api.app/v1/`, and the tenant ID is `459771` for all of them.

| Region | Server | Region code | Push login suffix |
|---|---|---|---|
| Europe, Rest of World | `gateway-mg-eu.soimt.com` | `eu` | `europecar` |
| Australia and New Zealand | `gateway-mg-au.soimt.com` | `au` | `au` |
| Brazil, Latin America and the Caribbean | `gateway-mg-br.soimt.com` | `br` | `sacar` |
| Israel | `gateway-mg-il.soimt.com` | `il` | `israel` |
| Mexico | `gateway-mg-use.soimt.com` | `use` * | `sacar` * |
| Turkey | `gateway-mg-tr.soimt.com` | `tr` | `turkey` |
| Middle East and North Africa | `gateway-mg-gcc.soimt.com` | `gcc` * | not known yet |
| Southern and East Africa | `gateway-mg-za.soimt.com` | `za` * | not known yet |
| Indonesia | `gateway-mg-id.soimt.com` | `id` * | not known yet |
| Thailand | `gateway-mg-th.soimt.com` | `th` | `AndroidThaiBom3` |

\* Not confirmed. These region codes follow the server's name, and Mexico's suffix is the Latin America app's because MG gives both the same app number.

Where the suffix isn't known yet, the integration uses `europecar`, so pushes aren't expected to arrive.
