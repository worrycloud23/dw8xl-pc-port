# Officer & Weapon ↔ LINKDATA Slot Reference

> Verified from `UpdateData/PATCH/DATA/UnitModelRsc.bin`, `LINKDATA0..3.IDX`, `LINKDATA` slot 1, and 1.04 `PATCH/DATA/`.
> Quick CLI lookup: `python scripts/modding/mod_tool.py lookup <query>` (supports English/Chinese names, `U081`, `W081`, or slot numbers; add `--json` for scripts/agents).

## Placement Rules

- Place slot overrides at: `UserData/mods/<mod>/linkdata/<PACK>/<slot>.bin` (optional label suffix allowed, e.g. `7602_lu_lingqi.bin`).
- **1.04 update shadows**: entries listing a `PATCH/DATA` file are shadowed when the 1.04 update is enabled. Put the Koei-compressed copy at `UserData/mods/<mod>/PATCH/DATA/<filename>` as well (the launcher **Import Model Wizard** checks this automatically).

## Playable Officers (U000–U081, 82 total)

| Code | Officer | Name | Faction | Default Pack | Default Slot | All Slots (Pack) | 1.04 `PATCH/DATA` Shadow |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `U000` | Xiahou Dun | 夏侯惇 | Wei | `LINKDATA1` | `702` | 702 (LINKDATA1), 703 (LINKDATA), 704 (LINKDATA1), 705 (LINKDATA1), 706 (LINKDATA1), 707 (LINKDATA1) | — |
| `U001` | Dian Wei | 典韦 | Wei | `LINKDATA1` | `708` | 708 (LINKDATA1), 709 (LINKDATA1), 710 (LINKDATA1) | — |
| `U002` | Sima Yi | 司马懿 | Jin | `LINKDATA` | `711` | 711 (LINKDATA), 712 (LINKDATA1), 713 (LINKDATA1) | — |
| `U003` | Zhang Liao | 张辽 | Wei | `LINKDATA1` | `714` | 714 (LINKDATA1), 715 (LINKDATA1), 716 (LINKDATA1), 717 (LINKDATA1) | `U003_Chouryou_04.bin.gz`, `U003_Chouryou_05.bin.gz` |
| `U004` | Cao Cao | 曹操 | Wei | `LINKDATA1` | `718` | 718 (LINKDATA1), 719 (LINKDATA1), 720 (LINKDATA1) | — |
| `U005` | Zhou Yu | 周瑜 | Wu | `LINKDATA1` | `721` | 721 (LINKDATA1), 722 (LINKDATA1), 723 (LINKDATA1) | — |
| `U006` | Lu Xun | 陆逊 | Wu | `LINKDATA2` | `724` | 724 (LINKDATA2), 725 (LINKDATA2), 726 (LINKDATA2) | — |
| `U007` | Sun Shangxiang | 孙尚香 | Wu | `LINKDATA` | `727` | 727 (LINKDATA), 728 (LINKDATA1), 729 (LINKDATA1), 730 (LINKDATA1) | — |
| `U008` | Gan Ning | 甘宁 | Wu | `LINKDATA2` | `731` | 731 (LINKDATA2), 732 (LINKDATA2), 733 (LINKDATA2) | — |
| `U009` | Sun Jian | 孙坚 | Wu | `LINKDATA1` | `734` | 734 (LINKDATA1), 735 (LINKDATA1), 736 (LINKDATA1) | — |
| `U010` | Zhao Yun | 赵云 | Shu | `LINKDATA1` | `737` | 737 (LINKDATA1), 738 (LINKDATA1), 739 (LINKDATA1) | — |
| `U011` | Guan Yu | 关羽 | Shu | `LINKDATA` | `740` | 740 (LINKDATA), 741 (LINKDATA1), 742 (LINKDATA1), 743 (LINKDATA1) | — |
| `U012` | Zhang Fei | 张飞 | Shu | `LINKDATA1` | `744` | 744 (LINKDATA1), 745 (LINKDATA1), 746 (LINKDATA1) | — |
| `U013` | Zhuge Liang | 诸葛亮 | Shu | `LINKDATA1` | `747` | 747 (LINKDATA1), 748 (LINKDATA1), 749 (LINKDATA1) | — |
| `U014` | Liu Bei | 刘备 | Shu | `LINKDATA` | `750` | 750 (LINKDATA), 751 (LINKDATA1), 752 (LINKDATA1) | — |
| `U015` | Diaochan | 貂蝉 | Other | `LINKDATA1` | `753` | 753 (LINKDATA1), 754 (LINKDATA1), 755 (LINKDATA1) | — |
| `U016` | Lu Bu | 吕布 | Other | `LINKDATA1` | `756` | 756 (LINKDATA1), 757 (LINKDATA1), 758 (LINKDATA1) | `U016_Ryofu_00.bin.gz` |
| `U017` | Xu Zhu | 许褚 | Wei | `LINKDATA1` | `759` | 759 (LINKDATA1), 760 (LINKDATA1), 761 (LINKDATA1) | — |
| `U018` | Xiahou Yuan | 夏侯渊 | Wei | `LINKDATA` | `762` | 762 (LINKDATA), 763 (LINKDATA1), 764 (LINKDATA1) | — |
| `U019` | Xu Huang | 徐晃 | Wei | `LINKDATA1` | `765` | 765 (LINKDATA1), 766 (LINKDATA1), 767 (LINKDATA1) | — |
| `U020` | Zhang He | 张郃 | Wei | `LINKDATA1` | `768` | 768 (LINKDATA1), 769 (LINKDATA1), 770 (LINKDATA1), 771 (LINKDATA1) | — |
| `U021` | Cao Ren | 曹仁 | Wei | `LINKDATA1` | `772` | 772 (LINKDATA1), 773 (LINKDATA1), 774 (LINKDATA1) | — |
| `U022` | Cao Pi | 曹丕 | Wei | `LINKDATA2` | `775` | 775 (LINKDATA2), 776 (LINKDATA2), 777 (LINKDATA2) | — |
| `U023` | Taishi Ci | 太史慈 | Wu | `LINKDATA1` | `778` | 778 (LINKDATA1), 779 (LINKDATA1), 780 (LINKDATA1), 781 (LINKDATA1) | — |
| `U024` | Lu Meng | 吕蒙 | Wu | `LINKDATA2` | `782` | 782 (LINKDATA2), 783 (LINKDATA2), 784 (LINKDATA2) | — |
| `U025` | Huang Gai | 黄盖 | Wu | `LINKDATA1` | `785` | 785 (LINKDATA1), 786 (LINKDATA1), 787 (LINKDATA1) | — |
| `U026` | Zhou Tai | 周泰 | Wu | `LINKDATA1` | `788` | 788 (LINKDATA1), 789 (LINKDATA1), 790 (LINKDATA1) | — |
| `U027` | Ling Tong | 凌统 | Wu | `LINKDATA2` | `791` | 791 (LINKDATA2), 792 (LINKDATA2), 793 (LINKDATA2) | — |
| `U028` | Sun Ce | 孙策 | Wu | `LINKDATA1` | `794` | 794 (LINKDATA1), 795 (LINKDATA1), 796 (LINKDATA1) | — |
| `U029` | Sun Quan | 孙权 | Wu | `LINKDATA` | `797` | 797 (LINKDATA), 798 (LINKDATA1), 799 (LINKDATA1) | — |
| `U030` | Ma Chao | 马超 | Shu | `LINKDATA2` | `800` | 800 (LINKDATA2), 801 (LINKDATA2), 802 (LINKDATA2) | — |
| `U031` | Huang Zhong | 黄忠 | Shu | `LINKDATA2` | `803` | 803 (LINKDATA2), 804 (LINKDATA2), 805 (LINKDATA2) | — |
| `U032` | Wei Yan | 魏延 | Shu | `LINKDATA2` | `806` | 806 (LINKDATA2), 807 (LINKDATA2), 808 (LINKDATA2) | — |
| `U033` | Guan Ping | 关平 | Shu | `LINKDATA2` | `809` | 809 (LINKDATA2), 810 (LINKDATA2), 811 (LINKDATA2) | — |
| `U034` | Pang Tong | 庞统 | Shu | `LINKDATA2` | `812` | 812 (LINKDATA2), 813 (LINKDATA2), 814 (LINKDATA2) | — |
| `U035` | Dong Zhuo | 董卓 | Other | `LINKDATA1` | `815` | 815 (LINKDATA1), 816 (LINKDATA1), 817 (LINKDATA1) | — |
| `U036` | Yuan Shao | 袁绍 | Other | `LINKDATA1` | `818` | 818 (LINKDATA1), 819 (LINKDATA1), 820 (LINKDATA1) | — |
| `U037` | Zhang Jiao | 张角 | Other | `LINKDATA2` | `821` | 821 (LINKDATA2), 822 (LINKDATA2), 823 (LINKDATA2) | — |
| `U038` | Zhenji | 甄宓 | Wei | `LINKDATA1` | `824` | 824 (LINKDATA1), 825 (LINKDATA1), 826 (LINKDATA1), 827 (LINKDATA1) | — |
| `U039` | Xiaoqiao | 小乔 | Wu | `LINKDATA2` | `828` | 828 (LINKDATA2), 829 (LINKDATA2), 830 (LINKDATA2) | — |
| `U040` | Yueying | 月英 | Shu | `LINKDATA2` | `831` | 831 (LINKDATA2), 832 (LINKDATA2), 833 (LINKDATA2) | — |
| `U041` | Meng Huo | 孟获 | Other | `LINKDATA2` | `834` | 834 (LINKDATA2), 835 (LINKDATA2), 836 (LINKDATA2) | — |
| `U042` | Cai Wenji | 蔡文姬 | Wei | `LINKDATA2` | `837` | 837 (LINKDATA2), 838 (LINKDATA2), 839 (LINKDATA2) | — |
| `U043` | Daqiao | 大乔 | Wu | `LINKDATA2` | `840` | 840 (LINKDATA2), 841 (LINKDATA2), 842 (LINKDATA2) | `U043_Daikyou_00.bin.gz` |
| `U044` | Jiang Wei | 姜维 | Shu | `LINKDATA2` | `843` | 843 (LINKDATA2), 844 (LINKDATA2), 845 (LINKDATA2), 846 (LINKDATA2) | — |
| `U045` | Jia Xu | 贾诩 | Wei | `LINKDATA1` | `847` | 847 (LINKDATA1), 848 (LINKDATA1), 849 (LINKDATA1), 850 (LINKDATA1) | — |
| `U046` | Sima Shi | 司马师 | Jin | `LINKDATA2` | `852` | 852 (LINKDATA2), 851 (LINKDATA2), 855 (LINKDATA2), 856 (LINKDATA2), 853 (LINKDATA2), 854 (LINKDATA2) | — |
| `U047` | Sima Zhao | 司马昭 | Jin | `LINKDATA` | `857` | 857 (LINKDATA), 858 (LINKDATA2), 859 (LINKDATA2) | — |
| `U048` | Deng Ai | 邓艾 | Jin | `LINKDATA2` | `860` | 860 (LINKDATA2), 861 (LINKDATA2), 862 (LINKDATA2) | `U048_Tougai_04.bin.gz`, `U048_Tougai_05.bin.gz` |
| `U049` | Wang Yuanji | 王元姬 | Jin | `LINKDATA2` | `863` | 863 (LINKDATA2), 864 (LINKDATA2), 865 (LINKDATA2) | `U049_Ougenki_04.bin.gz`, `U049_Ougenki_05.bin.gz` |
| `U050` | Zhong Hui | 钟会 | Jin | `LINKDATA2` | `866` | 866 (LINKDATA2), 867 (LINKDATA2), 868 (LINKDATA2), 869 (LINKDATA2) | — |
| `U051` | Zhuge Dan | 诸葛诞 | Jin | `LINKDATA2` | `870` | 870 (LINKDATA2), 871 (LINKDATA2), 872 (LINKDATA2), 873 (LINKDATA2) | — |
| `U052` | Xiahou Ba | 夏侯霸 | Jin | `LINKDATA2` | `874` | 874 (LINKDATA2), 875 (LINKDATA2), 876 (LINKDATA2), 877 (LINKDATA2), 878 (LINKDATA2), 879 (LINKDATA2), 880 (LINKDATA2), 881 (LINKDATA2) | — |
| `U053` | Guo Huai | 郭淮 | Jin | `LINKDATA2` | `882` | 882 (LINKDATA2), 883 (LINKDATA2), 884 (LINKDATA2) | — |
| `U054` | Ding Feng | 丁奉 | Wu | `LINKDATA2` | `885` | 885 (LINKDATA2), 886 (LINKDATA2), 887 (LINKDATA2) | — |
| `U055` | Liu Shan | 刘禅 | Shu | `LINKDATA2` | `888` | 888 (LINKDATA2), 889 (LINKDATA2), 890 (LINKDATA2) | — |
| `U056` | Xingcai | 星彩 | Shu | `LINKDATA2` | `891` | 891 (LINKDATA2), 892 (LINKDATA2), 893 (LINKDATA2) | — |
| `U057` | Lianshi | 练师 | Wu | `LINKDATA1` | `894` | 894 (LINKDATA1), 895 (LINKDATA1), 896 (LINKDATA1) | — |
| `U058` | Ma Dai | 马岱 | Shu | `LINKDATA2` | `897` | 897 (LINKDATA2), 898 (LINKDATA2), 899 (LINKDATA2) | — |
| `U059` | Zhurong | 祝融 | Other | `LINKDATA2` | `900` | 900 (LINKDATA2), 901 (LINKDATA2), 902 (LINKDATA2) | — |
| `U060` | Guan Suo | 关索 | Shu | `LINKDATA2` | `903` | 903 (LINKDATA2), 904 (LINKDATA2), 905 (LINKDATA2) | — |
| `U061` | Bao Sanniang | 鲍三娘 | Shu | `LINKDATA2` | `906` | 906 (LINKDATA2), 907 (LINKDATA2), 908 (LINKDATA2) | — |
| `U062` | Pang De | 庞德 | Wei | `LINKDATA2` | `909` | 909 (LINKDATA2), 910 (LINKDATA2), 911 (LINKDATA2) | — |
| `U063` | Wang Yi | 王异 | Wei | `LINKDATA2` | `912` | 912 (LINKDATA2), 913 (LINKDATA2), 914 (LINKDATA2) | `U063_Oui_00.bin.gz` |
| `U064` | Guo Jia | 郭嘉 | Wei | `LINKDATA1` | `915` | 915 (LINKDATA1), 916 (LINKDATA1), 917 (LINKDATA1) | — |
| `U065` | Xu Shu | 徐庶 | Shu | `LINKDATA2` | `918` | 918 (LINKDATA2), 919 (LINKDATA2), 920 (LINKDATA2), 921 (LINKDATA2) | — |
| `U066` | Zuo Ci | 左慈 | Other | `LINKDATA2` | `922` | 922 (LINKDATA2), 923 (LINKDATA2) | — |
| `U067` | Yue Jin | 乐进 | Wei | `LINKDATA1` | `924` | 924 (LINKDATA1), 925 (LINKDATA1) | — |
| `U068` | Li Dian | 李典 | Wei | `LINKDATA1` | `926` | 926 (LINKDATA1), 927 (LINKDATA1) | — |
| `U069` | Lu Su | 鲁肃 | Wu | `LINKDATA2` | `928` | 928 (LINKDATA2), 929 (LINKDATA2) | — |
| `U070` | Han Dang | 韩当 | Wu | `LINKDATA1` | `930` | 930 (LINKDATA1), 931 (LINKDATA1) | — |
| `U071` | Guan Xing | 关兴 | Shu | `LINKDATA2` | `932` | 932 (LINKDATA2), 933 (LINKDATA2) | — |
| `U072` | Zhang Bao | 张苞 | Shu | `LINKDATA2` | `934` | 934 (LINKDATA2), 935 (LINKDATA2) | — |
| `U073` | Guan Yinping | 关银屏 | Shu | `LINKDATA2` | `936` | 936 (LINKDATA2), 937 (LINKDATA2) | — |
| `U074` | Jia Chong | 贾充 | Jin | `LINKDATA2` | `938` | 938 (LINKDATA2), 939 (LINKDATA2) | — |
| `U075` | Wen Yang | 文鸯 | Jin | `LINKDATA2` | `940` | 940 (LINKDATA2), 941 (LINKDATA2), 942 (LINKDATA2), 943 (LINKDATA2) | — |
| `U076` | Zhang Chunhua | 张春华 | Jin | `LINKDATA2` | `944` | 944 (LINKDATA2), 945 (LINKDATA2) | — |
| `U077` | Yu Jin | 于禁 | Wei | `LINKDATA1` | `7594` | 7594 (LINKDATA1), 7595 (LINKDATA1) | — |
| `U078` | Zhu Ran | 朱然 | Wu | `LINKDATA2` | `7596` | 7596 (LINKDATA2), 7597 (LINKDATA2) | — |
| `U079` | Fa Zheng | 法正 | Shu | `LINKDATA2` | `7598` | 7598 (LINKDATA2), 7599 (LINKDATA2) | — |
| `U080` | Chen Gong | 陈宫 | Other | `LINKDATA1` | `7600` | 7600 (LINKDATA1), 7601 (LINKDATA1) | — |
| `U081` | Lu Lingqi | 吕玲绮 | Other | `LINKDATA1` | `7602` | 7602 (LINKDATA1), 7603 (LINKDATA1) | `U081_Ryoreiki_00.bin.gz` |

## Weapon Types (W000–W081, 82 total)

| Code | Weapon | Name | Pack | Slot | 1.04 `PATCH/DATA` Shadow |
| --- | --- | --- | --- | --- | --- |
| `W000` | Podao | 朴刀 | `LINKDATA` | `7827` | — |
| `W001` | Hand Axe | 手斧 | `LINKDATA1` | `7828` | — |
| `W002` | Whisk | 拂尘 | `LINKDATA` | `7829` | — |
| `W003` | Twin Axes | 双钺 | `LINKDATA1` | `7830` | — |
| `W004` | General Sword | 将剑 | `LINKDATA1` | `7831` | `W004_Shouken.bin.gz` |
| `W005` | Staff | 棍 | `LINKDATA1` | `7832` | — |
| `W006` | Swallow Swords | 飞燕剑 | `LINKDATA1` | `7833` | — |
| `W007` | Wheels | 圈 | `LINKDATA` | `7834` | — |
| `W008` | Chain and Sickle | 锁分铜 | `LINKDATA1` | `7835` | — |
| `W009` | Nine Rings Blade | 九环刀 | `LINKDATA1` | `7836` | — |
| `W010` | Dragon Spear | 龙枪 | `LINKDATA1` | `7837` | — |
| `W011` | Crescent Blade | 偃月刀 | `LINKDATA` | `7838` | — |
| `W012` | Twin Pikes | 双矛 | `LINKDATA1` | `7839` | `W012_Soubou.bin.gz` |
| `W013` | War Fan | 羽扇 | `LINKDATA1` | `7840` | — |
| `W014` | Twin Swords | 双剑 | `LINKDATA` | `7841` | — |
| `W015` | Chain Whip | 多节鞭 | `LINKDATA1` | `7842` | — |
| `W016` | Halberd | 方天戟 | `LINKDATA1` | `7843` | — |
| `W017` | Club | 碎棒 | `LINKDATA1` | `7844` | — |
| `W018` | Bow and Rod | 鞭箭弓 | `LINKDATA` | `7845` | — |
| `W019` | Great Axe | 大斧 | `LINKDATA1` | `7846` | `W019_Daifu.bin.gz` |
| `W020` | Claws | 钩爪 | `LINKDATA1` | `7847` | — |
| `W021` | Spiked Shield | 牙壁 | `LINKDATA1` | `7848` | — |
| `W022` | Double-Edged Trident | 双刃剑 | `LINKDATA1` | `7849` | `W022_Soujinken.bin.gz` |
| `W023` | Twin Rods | 双鞭 | `LINKDATA1` | `7850` | — |
| `W024` | Pike | 戟 | `LINKDATA1` | `7851` | — |
| `W025` | Armored Boat | 铁舟 | `LINKDATA1` | `7852` | — |
| `W026` | Curved Sword | 弧刀 | `LINKDATA1` | `7853` | `W026_Kotou.bin.gz` |
| `W027` | Three-Section Staff | 三节棍 | `LINKDATA1` | `7854` | `W027_Sansetsukon.bin.gz` |
| `W028` | Tonfa | 旋棍 | `LINKDATA1` | `7855` | — |
| `W029` | Sword | 刀 | `LINKDATA` | `7856` | — |
| `W030` | Spear | 枪 | `LINKDATA1` | `7857` | `W030_Yari.bin.gz` |
| `W031` | Bow | 弓 | `LINKDATA1` | `7858` | `W031_Yumi.bin.gz` |
| `W032` | Twin Blade | 长柄双刀 | `LINKDATA1` | `7859` | `W032_Nagaesoutou_05.bin.gz` |
| `W033` | Great Sword | 大剑 | `LINKDATA` | `7860` | — |
| `W034` | Great Fan | 翳扇 | `LINKDATA1` | `7861` | — |
| `W035` | Bombs | 炸弹 | `LINKDATA1` | `7862` | — |
| `W036` | Extending Blade | 伸细剑 | `LINKDATA1` | `7863` | — |
| `W037` | Shaman Rod | 锡杖 | `LINKDATA1` | `7864` | — |
| `W038` | Flute | 笛 | `LINKDATA1` | `7865` | — |
| `W039` | Iron Fan | 铁扇 | `LINKDATA1` | `7866` | — |
| `W040` | Dagger-Axe | 战戈 | `LINKDATA1` | `7867` | — |
| `W041` | Gloves | 鬼神手甲 | `LINKDATA1` | `7868` | — |
| `W042` | Harp | 箜篌 | `LINKDATA1` | `7869` | — |
| `W043` | Pugil Sticks | 双杖 | `LINKDATA1` | `7870` | — |
| `W044` | Double Voulge | 两刃枪 | `LINKDATA1` | `7871` | `W044_Ryoujinsou.bin.gz` |
| `W045` | Chain Sickle | 锁镰 | `LINKDATA1` | `7872` | — |
| `W046` | Lightning Sword | 迅雷剑 | `LINKDATA1` | `7873` | — |
| `W047` | Strike Blade | 烈击刀 | `LINKDATA` | `7874` | — |
| `W048` | Drill Lance | 螺旋枪 | `LINKDATA1` | `7875` | — |
| `W049` | Throwing Knives | 镖 | `LINKDATA1` | `7876` | — |
| `W050` | Flying Swords | 飞翔剑 | `LINKDATA1` | `7877` | — |
| `W051` | Short Pike | 短铁鞭 | `LINKDATA1` | `7878` | — |
| `W052` | Siege Spear | 破城枪 | `LINKDATA1` | `7879` | `W052_Hajousou.bin.gz` |
| `W053` | Arm Cannon | 连弩炮 | `LINKDATA1` | `7880` | — |
| `W054` | Crescent Edge | 断月刃 | `LINKDATA1` | `7881` | — |
| `W055` | Rapier | 细剑 | `LINKDATA1` | `7882` | — |
| `W056` | Sword and Shield | 盾牌剑 | `LINKDATA1` | `7883` | — |
| `W057` | Crossbow | 弩 | `LINKDATA1` | `7884` | — |
| `W058` | Brush | 妖笔 | `LINKDATA1` | `7885` | `W058_Youhitsu.bin.gz` |
| `W059` | Chakram | 飞刀 | `LINKDATA1` | `7886` | — |
| `W060` | Nunchaku | 双节棍 | `LINKDATA1` | `7887` | — |
| `W061` | Spinner | 旋刃盘 | `LINKDATA1` | `7888` | — |
| `W062` | Mace | 狼牙棒 | `LINKDATA1` | `7889` | — |
| `W063` | Trishula | 笔架叉 | `LINKDATA1` | `7890` | — |
| `W064` | Mace Rod | 打球棍 | `LINKDATA1` | `7891` | — |
| `W065` | Fencing Sword | 击剑 | `LINKDATA1` | `7892` | — |
| `W066` | Talismans | 咒符 | `LINKDATA1` | `7893` | `W066_Jufu.bin.gz` |
| `W067` | Double Hooks | 双钩 | `LINKDATA1` | `7894` | `W067_Soukou.bin.gz` |
| `W068` | Spinning Spear | 车旋戟 | `LINKDATA1` | `7895` | — |
| `W069` | Rake | 九齿钯 | `LINKDATA1` | `7896` | — |
| `W070` | Short Halberd | 短戟 | `LINKDATA1` | `7897` | `W070_Tangeki.bin.gz` |
| `W071` | Twin Wings | 双翼刀 | `LINKDATA1` | `7898` | `W071_Souyokutou.bin.gz` |
| `W072` | Bladebow | 连刃刺 | `LINKDATA1` | `7899` | — |
| `W073` | Dual-Headed Mace | 双头锤 | `LINKDATA1` | `7900` | — |
| `W074` | Throwing Blades | 舞投刃 | `LINKDATA1` | `7901` | — |
| `W075` | Throwing Spears | 掷枪 | `LINKDATA1` | `7902` | — |
| `W076` | Mantis Wires | 螳螂铁丝 | `LINKDATA1` | `7903` | — |
| `W077` | Three-Point Blade | 三尖刀 | `LINKDATA` | `7904` | — |
| `W078` | Flame Bow | 火焰弓 | `LINKDATA` | `7905` | — |
| `W079` | Woven Cloth | 连结布 | `LINKDATA` | `7906` | — |
| `W080` | Art of War Scroll | 兵法简 | `LINKDATA` | `7907` | — |
| `W081` | Crossed Pike | 十字戟 | `LINKDATA` | `7908` | — |
