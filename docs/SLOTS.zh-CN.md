# 武将 / 武器 ↔ LINKDATA 槽位速查表

> 本文由 `UpdateData/PATCH/DATA/UnitModelRsc.bin`、`LINKDATA0..3.IDX`、`LINKDATA` 槽位 1 与 1.04 `PATCH/DATA/` 实测生成。
> 命令行实时检索：`python scripts/modding/mod_tool.py lookup <关键词>`（支持中文名、英文名、`U081`、`W081`、槽位号，可加 `--json`）。

## 放置规则

- 模组替换某槽位时，把转换后的文件放到：`UserData/mods/<模组名>/linkdata/<包名>/<槽位号>.bin`（文件名后可附 `_说明`，例如 `7602_lu_lingqi.bin`）。
- **1.04 更新覆盖提醒**：表格中标出 `PATCH/DATA` 文件名的条目，在启用 1.04 更新补丁时游戏会优先读取 `UpdateData/PATCH/DATA/<文件名>`。做模组时请**同时**放入 `UserData/mods/<模组名>/PATCH/DATA/<文件名>`（启动器「导入模型向导」会自动勾选）。

## 可操作武将（U000–U081，共 82 人）

| 编号 | 武将 | 英文 | 势力 | 默认包 | 默认槽位 | 全部槽位（包） | 1.04 `PATCH/DATA` 覆盖 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `U000` | 夏侯惇 | Xiahou Dun | Wei | `LINKDATA1` | `702` | 702 (LINKDATA1), 703 (LINKDATA), 704 (LINKDATA1), 705 (LINKDATA1), 706 (LINKDATA1), 707 (LINKDATA1) | — |
| `U001` | 典韦 | Dian Wei | Wei | `LINKDATA1` | `708` | 708 (LINKDATA1), 709 (LINKDATA1), 710 (LINKDATA1) | — |
| `U002` | 司马懿 | Sima Yi | Jin | `LINKDATA` | `711` | 711 (LINKDATA), 712 (LINKDATA1), 713 (LINKDATA1) | — |
| `U003` | 张辽 | Zhang Liao | Wei | `LINKDATA1` | `714` | 714 (LINKDATA1), 715 (LINKDATA1), 716 (LINKDATA1), 717 (LINKDATA1) | `U003_Chouryou_04.bin.gz`、`U003_Chouryou_05.bin.gz` |
| `U004` | 曹操 | Cao Cao | Wei | `LINKDATA1` | `718` | 718 (LINKDATA1), 719 (LINKDATA1), 720 (LINKDATA1) | — |
| `U005` | 周瑜 | Zhou Yu | Wu | `LINKDATA1` | `721` | 721 (LINKDATA1), 722 (LINKDATA1), 723 (LINKDATA1) | — |
| `U006` | 陆逊 | Lu Xun | Wu | `LINKDATA2` | `724` | 724 (LINKDATA2), 725 (LINKDATA2), 726 (LINKDATA2) | — |
| `U007` | 孙尚香 | Sun Shangxiang | Wu | `LINKDATA` | `727` | 727 (LINKDATA), 728 (LINKDATA1), 729 (LINKDATA1), 730 (LINKDATA1) | — |
| `U008` | 甘宁 | Gan Ning | Wu | `LINKDATA2` | `731` | 731 (LINKDATA2), 732 (LINKDATA2), 733 (LINKDATA2) | — |
| `U009` | 孙坚 | Sun Jian | Wu | `LINKDATA1` | `734` | 734 (LINKDATA1), 735 (LINKDATA1), 736 (LINKDATA1) | — |
| `U010` | 赵云 | Zhao Yun | Shu | `LINKDATA1` | `737` | 737 (LINKDATA1), 738 (LINKDATA1), 739 (LINKDATA1) | — |
| `U011` | 关羽 | Guan Yu | Shu | `LINKDATA` | `740` | 740 (LINKDATA), 741 (LINKDATA1), 742 (LINKDATA1), 743 (LINKDATA1) | — |
| `U012` | 张飞 | Zhang Fei | Shu | `LINKDATA1` | `744` | 744 (LINKDATA1), 745 (LINKDATA1), 746 (LINKDATA1) | — |
| `U013` | 诸葛亮 | Zhuge Liang | Shu | `LINKDATA1` | `747` | 747 (LINKDATA1), 748 (LINKDATA1), 749 (LINKDATA1) | — |
| `U014` | 刘备 | Liu Bei | Shu | `LINKDATA` | `750` | 750 (LINKDATA), 751 (LINKDATA1), 752 (LINKDATA1) | — |
| `U015` | 貂蝉 | Diaochan | Other | `LINKDATA1` | `753` | 753 (LINKDATA1), 754 (LINKDATA1), 755 (LINKDATA1) | — |
| `U016` | 吕布 | Lu Bu | Other | `LINKDATA1` | `756` | 756 (LINKDATA1), 757 (LINKDATA1), 758 (LINKDATA1) | `U016_Ryofu_00.bin.gz` |
| `U017` | 许褚 | Xu Zhu | Wei | `LINKDATA1` | `759` | 759 (LINKDATA1), 760 (LINKDATA1), 761 (LINKDATA1) | — |
| `U018` | 夏侯渊 | Xiahou Yuan | Wei | `LINKDATA` | `762` | 762 (LINKDATA), 763 (LINKDATA1), 764 (LINKDATA1) | — |
| `U019` | 徐晃 | Xu Huang | Wei | `LINKDATA1` | `765` | 765 (LINKDATA1), 766 (LINKDATA1), 767 (LINKDATA1) | — |
| `U020` | 张郃 | Zhang He | Wei | `LINKDATA1` | `768` | 768 (LINKDATA1), 769 (LINKDATA1), 770 (LINKDATA1), 771 (LINKDATA1) | — |
| `U021` | 曹仁 | Cao Ren | Wei | `LINKDATA1` | `772` | 772 (LINKDATA1), 773 (LINKDATA1), 774 (LINKDATA1) | — |
| `U022` | 曹丕 | Cao Pi | Wei | `LINKDATA2` | `775` | 775 (LINKDATA2), 776 (LINKDATA2), 777 (LINKDATA2) | — |
| `U023` | 太史慈 | Taishi Ci | Wu | `LINKDATA1` | `778` | 778 (LINKDATA1), 779 (LINKDATA1), 780 (LINKDATA1), 781 (LINKDATA1) | — |
| `U024` | 吕蒙 | Lu Meng | Wu | `LINKDATA2` | `782` | 782 (LINKDATA2), 783 (LINKDATA2), 784 (LINKDATA2) | — |
| `U025` | 黄盖 | Huang Gai | Wu | `LINKDATA1` | `785` | 785 (LINKDATA1), 786 (LINKDATA1), 787 (LINKDATA1) | — |
| `U026` | 周泰 | Zhou Tai | Wu | `LINKDATA1` | `788` | 788 (LINKDATA1), 789 (LINKDATA1), 790 (LINKDATA1) | — |
| `U027` | 凌统 | Ling Tong | Wu | `LINKDATA2` | `791` | 791 (LINKDATA2), 792 (LINKDATA2), 793 (LINKDATA2) | — |
| `U028` | 孙策 | Sun Ce | Wu | `LINKDATA1` | `794` | 794 (LINKDATA1), 795 (LINKDATA1), 796 (LINKDATA1) | — |
| `U029` | 孙权 | Sun Quan | Wu | `LINKDATA` | `797` | 797 (LINKDATA), 798 (LINKDATA1), 799 (LINKDATA1) | — |
| `U030` | 马超 | Ma Chao | Shu | `LINKDATA2` | `800` | 800 (LINKDATA2), 801 (LINKDATA2), 802 (LINKDATA2) | — |
| `U031` | 黄忠 | Huang Zhong | Shu | `LINKDATA2` | `803` | 803 (LINKDATA2), 804 (LINKDATA2), 805 (LINKDATA2) | — |
| `U032` | 魏延 | Wei Yan | Shu | `LINKDATA2` | `806` | 806 (LINKDATA2), 807 (LINKDATA2), 808 (LINKDATA2) | — |
| `U033` | 关平 | Guan Ping | Shu | `LINKDATA2` | `809` | 809 (LINKDATA2), 810 (LINKDATA2), 811 (LINKDATA2) | — |
| `U034` | 庞统 | Pang Tong | Shu | `LINKDATA2` | `812` | 812 (LINKDATA2), 813 (LINKDATA2), 814 (LINKDATA2) | — |
| `U035` | 董卓 | Dong Zhuo | Other | `LINKDATA1` | `815` | 815 (LINKDATA1), 816 (LINKDATA1), 817 (LINKDATA1) | — |
| `U036` | 袁绍 | Yuan Shao | Other | `LINKDATA1` | `818` | 818 (LINKDATA1), 819 (LINKDATA1), 820 (LINKDATA1) | — |
| `U037` | 张角 | Zhang Jiao | Other | `LINKDATA2` | `821` | 821 (LINKDATA2), 822 (LINKDATA2), 823 (LINKDATA2) | — |
| `U038` | 甄宓 | Zhenji | Wei | `LINKDATA1` | `824` | 824 (LINKDATA1), 825 (LINKDATA1), 826 (LINKDATA1), 827 (LINKDATA1) | — |
| `U039` | 小乔 | Xiaoqiao | Wu | `LINKDATA2` | `828` | 828 (LINKDATA2), 829 (LINKDATA2), 830 (LINKDATA2) | — |
| `U040` | 月英 | Yueying | Shu | `LINKDATA2` | `831` | 831 (LINKDATA2), 832 (LINKDATA2), 833 (LINKDATA2) | — |
| `U041` | 孟获 | Meng Huo | Other | `LINKDATA2` | `834` | 834 (LINKDATA2), 835 (LINKDATA2), 836 (LINKDATA2) | — |
| `U042` | 蔡文姬 | Cai Wenji | Wei | `LINKDATA2` | `837` | 837 (LINKDATA2), 838 (LINKDATA2), 839 (LINKDATA2) | — |
| `U043` | 大乔 | Daqiao | Wu | `LINKDATA2` | `840` | 840 (LINKDATA2), 841 (LINKDATA2), 842 (LINKDATA2) | `U043_Daikyou_00.bin.gz` |
| `U044` | 姜维 | Jiang Wei | Shu | `LINKDATA2` | `843` | 843 (LINKDATA2), 844 (LINKDATA2), 845 (LINKDATA2), 846 (LINKDATA2) | — |
| `U045` | 贾诩 | Jia Xu | Wei | `LINKDATA1` | `847` | 847 (LINKDATA1), 848 (LINKDATA1), 849 (LINKDATA1), 850 (LINKDATA1) | — |
| `U046` | 司马师 | Sima Shi | Jin | `LINKDATA2` | `852` | 852 (LINKDATA2), 851 (LINKDATA2), 855 (LINKDATA2), 856 (LINKDATA2), 853 (LINKDATA2), 854 (LINKDATA2) | — |
| `U047` | 司马昭 | Sima Zhao | Jin | `LINKDATA` | `857` | 857 (LINKDATA), 858 (LINKDATA2), 859 (LINKDATA2) | — |
| `U048` | 邓艾 | Deng Ai | Jin | `LINKDATA2` | `860` | 860 (LINKDATA2), 861 (LINKDATA2), 862 (LINKDATA2) | `U048_Tougai_04.bin.gz`、`U048_Tougai_05.bin.gz` |
| `U049` | 王元姬 | Wang Yuanji | Jin | `LINKDATA2` | `863` | 863 (LINKDATA2), 864 (LINKDATA2), 865 (LINKDATA2) | `U049_Ougenki_04.bin.gz`、`U049_Ougenki_05.bin.gz` |
| `U050` | 钟会 | Zhong Hui | Jin | `LINKDATA2` | `866` | 866 (LINKDATA2), 867 (LINKDATA2), 868 (LINKDATA2), 869 (LINKDATA2) | — |
| `U051` | 诸葛诞 | Zhuge Dan | Jin | `LINKDATA2` | `870` | 870 (LINKDATA2), 871 (LINKDATA2), 872 (LINKDATA2), 873 (LINKDATA2) | — |
| `U052` | 夏侯霸 | Xiahou Ba | Jin | `LINKDATA2` | `874` | 874 (LINKDATA2), 875 (LINKDATA2), 876 (LINKDATA2), 877 (LINKDATA2), 878 (LINKDATA2), 879 (LINKDATA2), 880 (LINKDATA2), 881 (LINKDATA2) | — |
| `U053` | 郭淮 | Guo Huai | Jin | `LINKDATA2` | `882` | 882 (LINKDATA2), 883 (LINKDATA2), 884 (LINKDATA2) | — |
| `U054` | 丁奉 | Ding Feng | Wu | `LINKDATA2` | `885` | 885 (LINKDATA2), 886 (LINKDATA2), 887 (LINKDATA2) | — |
| `U055` | 刘禅 | Liu Shan | Shu | `LINKDATA2` | `888` | 888 (LINKDATA2), 889 (LINKDATA2), 890 (LINKDATA2) | — |
| `U056` | 星彩 | Xingcai | Shu | `LINKDATA2` | `891` | 891 (LINKDATA2), 892 (LINKDATA2), 893 (LINKDATA2) | — |
| `U057` | 练师 | Lianshi | Wu | `LINKDATA1` | `894` | 894 (LINKDATA1), 895 (LINKDATA1), 896 (LINKDATA1) | — |
| `U058` | 马岱 | Ma Dai | Shu | `LINKDATA2` | `897` | 897 (LINKDATA2), 898 (LINKDATA2), 899 (LINKDATA2) | — |
| `U059` | 祝融 | Zhurong | Other | `LINKDATA2` | `900` | 900 (LINKDATA2), 901 (LINKDATA2), 902 (LINKDATA2) | — |
| `U060` | 关索 | Guan Suo | Shu | `LINKDATA2` | `903` | 903 (LINKDATA2), 904 (LINKDATA2), 905 (LINKDATA2) | — |
| `U061` | 鲍三娘 | Bao Sanniang | Shu | `LINKDATA2` | `906` | 906 (LINKDATA2), 907 (LINKDATA2), 908 (LINKDATA2) | — |
| `U062` | 庞德 | Pang De | Wei | `LINKDATA2` | `909` | 909 (LINKDATA2), 910 (LINKDATA2), 911 (LINKDATA2) | — |
| `U063` | 王异 | Wang Yi | Wei | `LINKDATA2` | `912` | 912 (LINKDATA2), 913 (LINKDATA2), 914 (LINKDATA2) | `U063_Oui_00.bin.gz` |
| `U064` | 郭嘉 | Guo Jia | Wei | `LINKDATA1` | `915` | 915 (LINKDATA1), 916 (LINKDATA1), 917 (LINKDATA1) | — |
| `U065` | 徐庶 | Xu Shu | Shu | `LINKDATA2` | `918` | 918 (LINKDATA2), 919 (LINKDATA2), 920 (LINKDATA2), 921 (LINKDATA2) | — |
| `U066` | 左慈 | Zuo Ci | Other | `LINKDATA2` | `922` | 922 (LINKDATA2), 923 (LINKDATA2) | — |
| `U067` | 乐进 | Yue Jin | Wei | `LINKDATA1` | `924` | 924 (LINKDATA1), 925 (LINKDATA1) | — |
| `U068` | 李典 | Li Dian | Wei | `LINKDATA1` | `926` | 926 (LINKDATA1), 927 (LINKDATA1) | — |
| `U069` | 鲁肃 | Lu Su | Wu | `LINKDATA2` | `928` | 928 (LINKDATA2), 929 (LINKDATA2) | — |
| `U070` | 韩当 | Han Dang | Wu | `LINKDATA1` | `930` | 930 (LINKDATA1), 931 (LINKDATA1) | — |
| `U071` | 关兴 | Guan Xing | Shu | `LINKDATA2` | `932` | 932 (LINKDATA2), 933 (LINKDATA2) | — |
| `U072` | 张苞 | Zhang Bao | Shu | `LINKDATA2` | `934` | 934 (LINKDATA2), 935 (LINKDATA2) | — |
| `U073` | 关银屏 | Guan Yinping | Shu | `LINKDATA2` | `936` | 936 (LINKDATA2), 937 (LINKDATA2) | — |
| `U074` | 贾充 | Jia Chong | Jin | `LINKDATA2` | `938` | 938 (LINKDATA2), 939 (LINKDATA2) | — |
| `U075` | 文鸯 | Wen Yang | Jin | `LINKDATA2` | `940` | 940 (LINKDATA2), 941 (LINKDATA2), 942 (LINKDATA2), 943 (LINKDATA2) | — |
| `U076` | 张春华 | Zhang Chunhua | Jin | `LINKDATA2` | `944` | 944 (LINKDATA2), 945 (LINKDATA2) | — |
| `U077` | 于禁 | Yu Jin | Wei | `LINKDATA1` | `7594` | 7594 (LINKDATA1), 7595 (LINKDATA1) | — |
| `U078` | 朱然 | Zhu Ran | Wu | `LINKDATA2` | `7596` | 7596 (LINKDATA2), 7597 (LINKDATA2) | — |
| `U079` | 法正 | Fa Zheng | Shu | `LINKDATA2` | `7598` | 7598 (LINKDATA2), 7599 (LINKDATA2) | — |
| `U080` | 陈宫 | Chen Gong | Other | `LINKDATA1` | `7600` | 7600 (LINKDATA1), 7601 (LINKDATA1) | — |
| `U081` | 吕玲绮 | Lu Lingqi | Other | `LINKDATA1` | `7602` | 7602 (LINKDATA1), 7603 (LINKDATA1) | `U081_Ryoreiki_00.bin.gz` |

## 武器类型（W000–W081，共 82 种）

| 编号 | 武器 | 英文 | 包名 | 槽位 | 1.04 `PATCH/DATA` 覆盖 |
| --- | --- | --- | --- | --- | --- |
| `W000` | 朴刀 | Podao | `LINKDATA` | `7827` | — |
| `W001` | 手斧 | Hand Axe | `LINKDATA1` | `7828` | — |
| `W002` | 拂尘 | Whisk | `LINKDATA` | `7829` | — |
| `W003` | 双钺 | Twin Axes | `LINKDATA1` | `7830` | — |
| `W004` | 将剑 | General Sword | `LINKDATA1` | `7831` | `W004_Shouken.bin.gz` |
| `W005` | 棍 | Staff | `LINKDATA1` | `7832` | — |
| `W006` | 飞燕剑 | Swallow Swords | `LINKDATA1` | `7833` | — |
| `W007` | 圈 | Wheels | `LINKDATA` | `7834` | — |
| `W008` | 锁分铜 | Chain and Sickle | `LINKDATA1` | `7835` | — |
| `W009` | 九环刀 | Nine Rings Blade | `LINKDATA1` | `7836` | — |
| `W010` | 龙枪 | Dragon Spear | `LINKDATA1` | `7837` | — |
| `W011` | 偃月刀 | Crescent Blade | `LINKDATA` | `7838` | — |
| `W012` | 双矛 | Twin Pikes | `LINKDATA1` | `7839` | `W012_Soubou.bin.gz` |
| `W013` | 羽扇 | War Fan | `LINKDATA1` | `7840` | — |
| `W014` | 双剑 | Twin Swords | `LINKDATA` | `7841` | — |
| `W015` | 多节鞭 | Chain Whip | `LINKDATA1` | `7842` | — |
| `W016` | 方天戟 | Halberd | `LINKDATA1` | `7843` | — |
| `W017` | 碎棒 | Club | `LINKDATA1` | `7844` | — |
| `W018` | 鞭箭弓 | Bow and Rod | `LINKDATA` | `7845` | — |
| `W019` | 大斧 | Great Axe | `LINKDATA1` | `7846` | `W019_Daifu.bin.gz` |
| `W020` | 钩爪 | Claws | `LINKDATA1` | `7847` | — |
| `W021` | 牙壁 | Spiked Shield | `LINKDATA1` | `7848` | — |
| `W022` | 双刃剑 | Double-Edged Trident | `LINKDATA1` | `7849` | `W022_Soujinken.bin.gz` |
| `W023` | 双鞭 | Twin Rods | `LINKDATA1` | `7850` | — |
| `W024` | 戟 | Pike | `LINKDATA1` | `7851` | — |
| `W025` | 铁舟 | Armored Boat | `LINKDATA1` | `7852` | — |
| `W026` | 弧刀 | Curved Sword | `LINKDATA1` | `7853` | `W026_Kotou.bin.gz` |
| `W027` | 三节棍 | Three-Section Staff | `LINKDATA1` | `7854` | `W027_Sansetsukon.bin.gz` |
| `W028` | 旋棍 | Tonfa | `LINKDATA1` | `7855` | — |
| `W029` | 刀 | Sword | `LINKDATA` | `7856` | — |
| `W030` | 枪 | Spear | `LINKDATA1` | `7857` | `W030_Yari.bin.gz` |
| `W031` | 弓 | Bow | `LINKDATA1` | `7858` | `W031_Yumi.bin.gz` |
| `W032` | 长柄双刀 | Twin Blade | `LINKDATA1` | `7859` | `W032_Nagaesoutou_05.bin.gz` |
| `W033` | 大剑 | Great Sword | `LINKDATA` | `7860` | — |
| `W034` | 翳扇 | Great Fan | `LINKDATA1` | `7861` | — |
| `W035` | 炸弹 | Bombs | `LINKDATA1` | `7862` | — |
| `W036` | 伸细剑 | Extending Blade | `LINKDATA1` | `7863` | — |
| `W037` | 锡杖 | Shaman Rod | `LINKDATA1` | `7864` | — |
| `W038` | 笛 | Flute | `LINKDATA1` | `7865` | — |
| `W039` | 铁扇 | Iron Fan | `LINKDATA1` | `7866` | — |
| `W040` | 战戈 | Dagger-Axe | `LINKDATA1` | `7867` | — |
| `W041` | 鬼神手甲 | Gloves | `LINKDATA1` | `7868` | — |
| `W042` | 箜篌 | Harp | `LINKDATA1` | `7869` | — |
| `W043` | 双杖 | Pugil Sticks | `LINKDATA1` | `7870` | — |
| `W044` | 两刃枪 | Double Voulge | `LINKDATA1` | `7871` | `W044_Ryoujinsou.bin.gz` |
| `W045` | 锁镰 | Chain Sickle | `LINKDATA1` | `7872` | — |
| `W046` | 迅雷剑 | Lightning Sword | `LINKDATA1` | `7873` | — |
| `W047` | 烈击刀 | Strike Blade | `LINKDATA` | `7874` | — |
| `W048` | 螺旋枪 | Drill Lance | `LINKDATA1` | `7875` | — |
| `W049` | 镖 | Throwing Knives | `LINKDATA1` | `7876` | — |
| `W050` | 飞翔剑 | Flying Swords | `LINKDATA1` | `7877` | — |
| `W051` | 短铁鞭 | Short Pike | `LINKDATA1` | `7878` | — |
| `W052` | 破城枪 | Siege Spear | `LINKDATA1` | `7879` | `W052_Hajousou.bin.gz` |
| `W053` | 连弩炮 | Arm Cannon | `LINKDATA1` | `7880` | — |
| `W054` | 断月刃 | Crescent Edge | `LINKDATA1` | `7881` | — |
| `W055` | 细剑 | Rapier | `LINKDATA1` | `7882` | — |
| `W056` | 盾牌剑 | Sword and Shield | `LINKDATA1` | `7883` | — |
| `W057` | 弩 | Crossbow | `LINKDATA1` | `7884` | — |
| `W058` | 妖笔 | Brush | `LINKDATA1` | `7885` | `W058_Youhitsu.bin.gz` |
| `W059` | 飞刀 | Chakram | `LINKDATA1` | `7886` | — |
| `W060` | 双节棍 | Nunchaku | `LINKDATA1` | `7887` | — |
| `W061` | 旋刃盘 | Spinner | `LINKDATA1` | `7888` | — |
| `W062` | 狼牙棒 | Mace | `LINKDATA1` | `7889` | — |
| `W063` | 笔架叉 | Trishula | `LINKDATA1` | `7890` | — |
| `W064` | 打球棍 | Mace Rod | `LINKDATA1` | `7891` | — |
| `W065` | 击剑 | Fencing Sword | `LINKDATA1` | `7892` | — |
| `W066` | 咒符 | Talismans | `LINKDATA1` | `7893` | `W066_Jufu.bin.gz` |
| `W067` | 双钩 | Double Hooks | `LINKDATA1` | `7894` | `W067_Soukou.bin.gz` |
| `W068` | 车旋戟 | Spinning Spear | `LINKDATA1` | `7895` | — |
| `W069` | 九齿钯 | Rake | `LINKDATA1` | `7896` | — |
| `W070` | 短戟 | Short Halberd | `LINKDATA1` | `7897` | `W070_Tangeki.bin.gz` |
| `W071` | 双翼刀 | Twin Wings | `LINKDATA1` | `7898` | `W071_Souyokutou.bin.gz` |
| `W072` | 连刃刺 | Bladebow | `LINKDATA1` | `7899` | — |
| `W073` | 双头锤 | Dual-Headed Mace | `LINKDATA1` | `7900` | — |
| `W074` | 舞投刃 | Throwing Blades | `LINKDATA1` | `7901` | — |
| `W075` | 掷枪 | Throwing Spears | `LINKDATA1` | `7902` | — |
| `W076` | 螳螂铁丝 | Mantis Wires | `LINKDATA1` | `7903` | — |
| `W077` | 三尖刀 | Three-Point Blade | `LINKDATA` | `7904` | — |
| `W078` | 火焰弓 | Flame Bow | `LINKDATA` | `7905` | — |
| `W079` | 连结布 | Woven Cloth | `LINKDATA` | `7906` | — |
| `W080` | 兵法简 | Art of War Scroll | `LINKDATA` | `7907` | — |
| `W081` | 十字戟 | Crossed Pike | `LINKDATA` | `7908` | — |
